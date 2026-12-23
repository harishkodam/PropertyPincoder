from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.contrib.auth.hashers import make_password
from django.contrib.auth.hashers import check_password
from django.shortcuts import get_object_or_404
from .models import *
from .serializers import *
from landnest_admin.models import *
from dateutil.relativedelta import relativedelta
from django.utils import timezone
from datetime import datetime, timedelta
from django.core.cache import cache
from cache_config import (
    cache_manager,
    get_total_users_count,
    get_user_type_count,
    update_total_users_count,
    update_user_type_count,
    bump_cache_version,
    versioned_cache_key,
)
from uuid import uuid4
import random
import re
from functools import lru_cache
import string
from django.db.models import F, Q
from django.conf import settings
import os
import json
import razorpay
from django.core.cache import cache

import uuid
import random
from django.core.mail import send_mail

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.utils import extend_schema
import razorpay

import razorpay
from django.http import JsonResponse
from django.shortcuts import render

from meilisearch_helpers import (
    get_meilisearch_user_index, 
    MEILISEARCH_DISPLAYED_ATTRIBUTES, 
    MEILISEARCH_SEARCHABLE_ATTRIBUTES,
    get_meilisearch_consultant_index,
    MEILI_CONSULTANT_DISPLAYED
)

from notifications import send_fcm_notification

from .utils import send_sms_otp

def normalize_search_query(search_query):
    if not search_query:
        return ''
    return re.sub(r'\s+', ' ', search_query.strip())


def matches_minimum_search_ratio(search_query, record):
    tokens = [token.lower() for token in re.findall(r'\w+', search_query) if token]
    if not tokens:
        return True

    text = ' '.join(
        str(record.get(field, '') or '').lower() for field in MEILISEARCH_SEARCHABLE_ATTRIBUTES
    )
    matched = sum(1 for token in tokens if token in text)
    return matched / len(tokens) >= 0.5


def build_search_cache_key(search_query, user_type_filter, page, page_size, chunk, chunk_number):
    safe_search = re.sub(r'[^A-Za-z0-9_]+', '_', (search_query or '').strip().lower()) if search_query else 'all'
    safe_user_type = re.sub(r'[^A-Za-z0-9_]+', '_', (user_type_filter or '').strip().lower()) if user_type_filter else 'all'
    return f"users_search_{safe_search}_{safe_user_type}_{page}_{page_size}_{chunk}_{chunk_number}"


def get_user_filter(user_type_filter):
    user_filter = {'role': 'User'}
    if user_type_filter:
        if user_type_filter == 'Old Users':
            user_filter['user_type'] = None
        else:
            user_filter['user_type'] = user_type_filter
    return user_filter


def perform_meilisearch_users(search_query, user_type_filter, actual_offset, actual_page_size):
    print('user_type_filter', user_type_filter)
    index = get_meilisearch_user_index()
    if not index:
        return None, None

    filter_clauses = ['role = "User"']
    if user_type_filter:
        if user_type_filter == 'Old Users':
            filter_clauses.append('user_type IS NULL')
        else:
            filter_clauses.append(f'user_type = "{user_type_filter}"')

    print('user_type_filter 2', user_type_filter)
    print('search_query 2', search_query)
    print('filter_clauses 2', filter_clauses)
    options = {
        'filter': filter_clauses,
        'attributesToRetrieve': MEILISEARCH_DISPLAYED_ATTRIBUTES,
        'offset': actual_offset,
        'limit': min(max(actual_page_size, 20) * 5, 1000),
        'matchingStrategy': 'all' if len(re.findall(r'\w+', search_query)) > 1 else 'last',
    }

    try:
        search_result = index.search(search_query, options)
        hits = search_result.get('hits', [])
        filtered_hits = [hit for hit in hits if matches_minimum_search_ratio(search_query, hit)]
        total_count = search_result.get('estimatedTotalHits') or search_result.get('nbHits') or len(filtered_hits)
        return filtered_hits[:actual_page_size], total_count
    except Exception:
        return None, None


def perform_db_search_users(search_query, user_type_filter, actual_offset, actual_page_size):
    print('user_type_filter 3', user_type_filter)
    print('search_query 3', search_query)
    user_filter = get_user_filter(user_type_filter)
    print('user_filter', user_filter)
    search_q = (
        Q(first_name__icontains=search_query) |
        Q(last_name__icontains=search_query) |
        Q(email__icontains=search_query) |
        Q(mobile_no__icontains=search_query) |
        Q(state__icontains=search_query) |
        Q(city__icontains=search_query) |
        Q(user_type__icontains=search_query)
    )
    print('search_q', search_q)
    queryset = User.objects.filter(**user_filter).filter(search_q).prefetch_related(
        'user_features', 'user_properties', 'user_prop_req', 'user_best_deals'
    ).order_by('-user_id')

    total_count = queryset.count()
    users = queryset[actual_offset:actual_offset + actual_page_size]
    serializer = UserSerializer(users, many=True)
    return serializer.data, total_count

# from rest_framework_simplejwt.tokens import RefreshToken, TokenError
# from rest_framework.permissions import IsAuthenticated
# from rest_framework_simplejwt.authentication import JWTAuthentication


# def get_tokens_for_custom_user(custom_user):
#     refresh = RefreshToken()
#     refresh['user_id'] = custom_user.user_id
#     refresh['username'] = custom_user.username
#     refresh['email'] = custom_user.email
#     refresh['role'] = custom_user.role.role_name  # or role_id

#     return {
#         'refresh': str(refresh),
#         'access': str(refresh.access_token),
#     }

@method_decorator(csrf_exempt, name='dispatch')
class ValidateSessionAPIView(APIView):
    def get(self, request):
        return Response({"message": "Session valid"})



@method_decorator(csrf_exempt, name='dispatch')
class RoleListCreateAPIView(APIView):
    def get(self, request):
        try:
            roles = Role.objects.all().order_by('-role_id')
            serializer = RoleSerializer(roles, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @extend_schema(request=RoleSerializer)
    def post(self, request):
        
        role_name = request.data.get('role_name')
     
        if Role.objects.filter(role_name=role_name).exists():            
            return Response({'error': 'This role already exists.'}, status=status.HTTP_400_BAD_REQUEST)        

        try:
            serializer = RoleSerializer(data=request.data)
            if serializer.is_valid():
                role = serializer.save()

                rolePermission.objects.create(role_name=role)


                return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class RoleDetailAPIView(APIView):
    def get(self, request, pk):
        try:
            role = get_object_or_404(Role, pk=pk)
            serializer = RoleSerializer(role)
            return Response(serializer.data)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=RoleSerializer)
    def put(self, request, pk):
        try:
            role = get_object_or_404(Role, pk=pk)
            serializer = RoleSerializer(role, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            role = get_object_or_404(Role, pk=pk)
            role.delete()
            return Response({'message': 'role deleted successfully'})            
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class RolePermissionDetailAPIView(APIView):
    @extend_schema(request=rolePermissionSerializer)
    def put(self, request, pk):
        try:
            permission = get_object_or_404(rolePermission, pk=pk)
            serializer = rolePermissionSerializer(permission, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
       


# @method_decorator(csrf_exempt, name='dispatch')
# class RegSendOTPAPIView(APIView):
#     @extend_schema(request=sendotpserializer)
#     def post(self, request):
#         try:

#             email = request.data.get('email')
#             mobile_no = request.data.get('mobile_no')               

#             if not email:
#                 return Response({"status": False, "message": "Email is required."}, status=status.HTTP_400_BAD_REQUEST)


#             if User.objects.filter(email = email).exists():
#                 return Response({'error': 'This email already exists.'}, status=status.HTTP_400_BAD_REQUEST)
            
#             if User.objects.filter(mobile_no = mobile_no).exists():
#                 return Response({'error': 'This mobile number already exists.'}, status=status.HTTP_400_BAD_REQUEST)      

#             otp = str(random.randint(1000, 9999))

#             # Save OTP
#             UserOTP.objects.create(email=email, otp=otp)

#             # Send OTP via email            
#             send_mail(
#                 subject='Your OTP for Password Reset',
#                 message=f'Hello, \n\nYour OTP is: {otp}',
#                 from_email=settings.EMAIL_HOST_USER,   
#                 recipient_list=[email],
#                 fail_silently=False,
#             )

#             return Response({"status": True, "message": "OTP sent successfully."}, status=status.HTTP_200_OK)

#         except Exception as e:
#             return Response({"status": False, "message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)





import logging
import random
import smtplib
import socket

from django.conf import settings
from django.core.mail import send_mail
from django.core.exceptions import ImproperlyConfigured

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

logger = logging.getLogger(__name__)

import requests



@method_decorator(csrf_exempt, name='dispatch')
class RegSendOTPAPIView(APIView):

    @extend_schema(request=verifyotpserializer)
    def post(self, request):

        mobile_no = request.data.get("mobile_no")

        # Mobile number validation
        if not mobile_no:
            return Response({
                "status": False,
                "message": "Mobile number is required."
            }, status=status.HTTP_400_BAD_REQUEST)

        # Check existing mobile number
        if User.objects.filter(mobile_no=mobile_no).exists():
            return Response({
                "status": False,
                "message": "This mobile number already exists."
            }, status=status.HTTP_400_BAD_REQUEST)

        # Generate 4-digit OTP
        otp = str(random.randint(1000, 9999))

        try:

            # Send OTP using reusable SMS utility
            sms_response = send_sms_otp(mobile_no, otp)

            # Save OTP after SMS request succeeds
            UserOTP.objects.create(
                mobile_no=mobile_no,
                otp=otp
            )

            return Response({
                "status": True,
                "message": "OTP sent successfully to your mobile number."
            }, status=status.HTTP_200_OK)

        except requests.exceptions.Timeout:
            logger.exception("SMSJUST request timed out")

            return Response({
                "status": False,
                "error_type": "SMS_TIMEOUT",
                "message": "SMS service timed out. Please try again."
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except requests.exceptions.RequestException:
            logger.exception("SMSJUST API request failed")

            return Response({
                "status": False,
                "error_type": "SMS_API_ERROR",
                "message": "Unable to send OTP. Please try again later."
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except ImproperlyConfigured as exc:
            logger.exception("SMS configuration error")

            return Response({
                "status": False,
                "error_type": "SMS_CONFIGURATION_ERROR",
                "message": (
                    str(exc) if settings.DEBUG
                    else "SMS service configuration is incomplete."
                )
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except Exception:
            logger.exception("Unexpected error in RegSendOTPAPIView")

            return Response({
                "status": False,
                "error_type": "UNEXPECTED_ERROR",
                "message": "An unexpected error occurred while sending OTP."
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class RegVerifyOTPAPIView(APIView):

    @extend_schema(request=verifyotpserializer)
    def post(self, request):

        try:
            mobile_no = request.data.get('mobile_no')
            otp = request.data.get('otp')

            if not mobile_no or not otp:
                return Response({
                    "status": False,
                    "message": "Mobile number and OTP are required."
                }, status=status.HTTP_400_BAD_REQUEST)

            # Get latest OTP for this mobile number
            otp_rec = UserOTP.objects.filter(
                mobile_no=mobile_no
            ).order_by('-pk').first()

            if otp_rec and otp_rec.otp == str(otp):

                return Response({
                    "status": True,
                    "message": "OTP verified."
                }, status=status.HTTP_200_OK)

            else:
                return Response({
                    "status": False,
                    "message": "Invalid OTP or mobile number."
                }, status=status.HTTP_400_BAD_REQUEST)

        except Exception:
            logger.exception("Unexpected error in RegVerifyOTPAPIView")

            return Response({
                "status": False,
                "message": "An unexpected error occurred."
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)






@method_decorator(csrf_exempt, name='dispatch')
class UserListCreateAPIView(APIView):
    def get(self, request):
        try:
            # Get pagination parameters
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            chunk = int(request.GET.get('chunk', 100))  # Default chunk size
            offset = (page - 1) * page_size
            
            # Get filtering parameters
            user_type_filter = request.GET.get('user_type', '')
            search_query = normalize_search_query(request.GET.get('search_query') or request.GET.get('search') or '')
            
            # Validate page_size
            allowed_page_sizes = [10, 20, 30, 40, 50, 100, 500, 1000, 5000]
            if page_size not in allowed_page_sizes:
                page_size = 20
            
            # For progressive fetching, determine cache key and parameters
            # Sanitize user_type for cache key (remove spaces and special characters)
            safe_user_type = user_type_filter.replace(' ', '_').replace('/', '_').replace('%', '_') if user_type_filter else 'all'
            
            if page_size > 100 and request.GET.get('chunk_number') is not None:
                # Progressive loading for any page with chunk_number parameter
                actual_page_size = chunk
                chunk_number = int(request.GET.get('chunk_number', 0))
                actual_offset = offset + (chunk_number * chunk)
            else:
                # Regular pagination for non-progressive requests
                actual_page_size = page_size
                actual_offset = offset
                chunk_number = 0
            
            if search_query:
                cache_key = build_search_cache_key(search_query, user_type_filter, page, page_size, chunk, chunk_number) + "_v2"
            else:
                if page_size > 100 and request.GET.get('chunk_number') is not None:
                    cache_key = f"users_list_{page}_{page_size}_{chunk}_{chunk_number}_{safe_user_type}_v2"
                else:
                    cache_key = f"users_list_{page}_{page_size}_{safe_user_type}_v2"

            cache_key = versioned_cache_key(cache_key, "users")
            
            # Try to get from cache first using cache manager
            cached_data = cache_manager.get(cache_key)
            if cached_data:
                try:
                    return Response(json.loads(cached_data), status=status.HTTP_200_OK)
                except (json.JSONDecodeError, TypeError):
                    pass  # Invalid cache data, continue with database query
            
            print('search_query', search_query)
            if search_query:                
                users_data, total_count = perform_meilisearch_users(
                    search_query,
                    user_type_filter,
                    actual_offset,
                    actual_page_size
                )
                if users_data is None:
                    users_data, total_count = perform_db_search_users(
                        search_query,
                        user_type_filter,
                        actual_offset,
                        actual_page_size
                    )

                total_count = total_count or 0
                total_pages = (total_count + page_size - 1) // page_size
                has_next = page < total_pages
                has_previous = page > 1
                response_data = {
                    'data': users_data,
                    'pagination': {
                        'current_page': page,
                        'page_size': page_size,
                        'total_count': total_count,
                        'total_pages': total_pages,
                        'has_next': has_next,
                        'has_previous': has_previous,
                        'next_page': page + 1 if has_next else None,
                        'previous_page': page - 1 if has_previous else None,
                        'search_query': search_query,
                        'user_type': user_type_filter,
                    }
                }
                try:
                    response_json = json.dumps(response_data, default=str)
                    cache_manager.set(cache_key, response_json, timeout=300)
                except Exception:
                    pass
                return Response(response_data, status=status.HTTP_200_OK)
            
            # Get total count for pagination info using global variable (fast)
            if user_type_filter:
                total_count = get_user_type_count(user_type_filter)
            else:
                total_count = get_total_users_count()
            
            # Apply user_type filter if provided
            user_filter = {}
            if user_type_filter:
                user_filter['user_type'] = user_type_filter
            
            # Get paginated users with filters and optimized query
            users = User.objects.filter(**user_filter).prefetch_related(
                'user_features', 'user_properties', 'user_prop_req', 'user_best_deals'
            ).order_by('-user_id')[actual_offset:actual_offset + actual_page_size]
            serializer = UserSerializer(users, many=True)
            
            # Calculate pagination info
            total_pages = (total_count + page_size - 1) // page_size
            has_next = page < total_pages
            has_previous = page > 1
            
            response_data = {
                'data': serializer.data,
                'pagination': {
                    'current_page': page,
                    'page_size': page_size,
                    'total_count': total_count,
                    'total_pages': total_pages,
                    'has_next': has_next,
                    'has_previous': has_previous,
                    'next_page': page + 1 if has_next else None,
                    'previous_page': page - 1 if has_previous else None,
                }
            }
            
            # Try to cache the result using cache manager
            try:
                response_json = json.dumps(response_data, default=str)
                cache_manager.set(cache_key, response_json, timeout=300)
            except Exception:
                pass  # Cache not available, continue
            
            return Response(response_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @extend_schema(request=UserSerializer)
    def post(self, request):
        
        username = request.data.get('username')
        email = request.data.get('email')
        mobile_no = request.data.get('mobile_no')   
        referred_by = request.data.get('referred_by', None)             
        
        if User.objects.filter(email = email).exists():
            return Response({'error': 'This email already exists.'}, status=status.HTTP_400_BAD_REQUEST)
        
        if User.objects.filter(mobile_no = mobile_no).exists():
            return Response({'error': 'This mobile number already exists.'}, status=status.HTTP_400_BAD_REQUEST)       

        try:            
            user_data = request.data.copy()            

            if referred_by:
                try:
                    referred_user = User.objects.get(mobile_no=referred_by)
                    user_data['referred_by'] = referred_user.user_id                                
                except User.DoesNotExist:
                    return Response({'error': 'Referred by code is invalid.'}, status=status.HTTP_400_BAD_REQUEST)
            else:
                user_data['referred_by'] = None


            serializer = UserSerializer(data=user_data)
            if serializer.is_valid():
                user = serializer.save()

                # Auto assign Free plans to new user for all available user types
                free_user_types = subAdminplans.objects.filter(
                    plan_name='Free',
                    status=True
                ).exclude(user_type__isnull=True).exclude(user_type='').values_list('user_type', flat=True).distinct()

                now = timezone.now()
                assigned_types = []

                for user_type in free_user_types:
                    active_exists = sub_user.objects.filter(
                        user_id=user,
                        user_type=user_type,
                        status=True
                    ).filter(
                        Q(expired_date__isnull=True) | Q(expired_date__gt=now)
                    ).exists()

                    if active_exists:
                        continue

                    plan = subAdminplans.objects.filter(plan_name='Free', user_type=user_type, status=True).first()
                    if not plan:
                        continue


                    if plan.trial_days:
                        expired_date = now + timedelta(days=plan.trial_days or 0) if plan.trial_days else None
                    else:
                        expired_date = None

                    sub_user.objects.create(
                        user_id=user,
                        plan_name=plan.plan_name,
                        razor_plan_id=plan.razor_plan_id,
                        user_type=user_type,
                        charges=plan.charges,
                        buyer_no_unlimited=plan.buyer_no_unlimited,
                        buyer_no=plan.buyer_no,
                        no_of_properties_unlimited=plan.no_of_properties_unlimited,
                        no_of_liked_data_unlimited=plan.no_of_liked_data_unlimited,
                        matching_enquiry_unlimited=plan.matching_enquiry_unlimited,
                        no_of_properties=plan.no_of_properties,
                        no_of_liked_data=plan.no_of_liked_data,
                        matching_enquiry=plan.matching_enquiry,
                        expired_date=expired_date,
                        status=True,
                        sub_type='New'
                    )

                    features, created = UserFeatures.objects.get_or_create(
                        user_id=user,
                        user_type=user_type,
                        defaults={
                            'buyer_no_unlimited': plan.buyer_no_unlimited,
                            'buyer_no': plan.buyer_no,
                            'no_of_properties_unlimited': plan.no_of_properties_unlimited,
                            'no_of_liked_data_unlimited': plan.no_of_liked_data_unlimited,
                            'matching_enquiry_unlimited': plan.matching_enquiry_unlimited,
                            'no_of_properties': plan.no_of_properties,
                            'no_of_liked_data': plan.no_of_liked_data,
                            'matching_enquiry': plan.matching_enquiry,
                        }
                    )

                    if not created:
                        features.buyer_no_unlimited = plan.buyer_no_unlimited
                        features.buyer_no = plan.buyer_no
                        features.no_of_properties_unlimited = plan.no_of_properties_unlimited
                        features.no_of_liked_data_unlimited = plan.no_of_liked_data_unlimited
                        features.matching_enquiry_unlimited = plan.matching_enquiry_unlimited
                        features.no_of_properties = plan.no_of_properties
                        features.no_of_liked_data = plan.no_of_liked_data
                        features.matching_enquiry = plan.matching_enquiry
                        features.save()

                    assigned_types.append(user_type)

                # Create UserOfferClaim for valid offers
                now = timezone.now()
                try:
                    valid_offers = offers.objects.filter(status=True).filter(
                        Q(valid_life_time=True) |
                        Q(valid_from__lte=now, valid_to__gte=now)
                    )
                except Exception:
                    valid_offers = None

                if valid_offers:
                    for offer in valid_offers:
                        UserOfferClaim.objects.get_or_create(
                            user_id=user,
                            offer_id=offer,
                            defaults={
                                'claimed_status': False,
                                'no_of_times': offer.no_of_times,
                                'no_of_claimed': 0,
                                'claimed_at': None,
                            }
                        )
                
                # Update cached counts for list pagination
                if user.role == 'User':
                    update_total_users_count(increment=1)
                    update_user_type_count(user.user_type, increment=1)
                bump_cache_version("users")

                return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@method_decorator(csrf_exempt, name='dispatch')
class UserGetUserTypeAPIView(APIView):
    
    def get(self, request):
        """GET method for user_type filtering with pagination and progressive fetch"""
        try:
            # Get pagination and filtering parameters
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            chunk = int(request.GET.get('chunk', 100))
            user_type_filter = request.GET.get('user_type', '')
            search_query = normalize_search_query(request.GET.get('search_query') or request.GET.get('search') or '')
            
            print('user_type_filter', user_type_filter)
            # Validate page_size
            allowed_page_sizes = [10, 20, 30, 40, 50, 100, 500, 1000, 5000]
            if page_size not in allowed_page_sizes:
                page_size = 20
            
            offset = (page - 1) * page_size
            
            # For progressive fetching, determine cache key and parameters
            # Sanitize user_type for cache key (remove spaces and special characters)
            safe_user_type = user_type_filter.replace(' ', '_').replace('/', '_').replace('%', '_') if user_type_filter else 'all'
            
            print('safe_user_type', safe_user_type)
            if page_size > 100 and request.GET.get('chunk_number') is not None:
                # Progressive loading for any page with chunk_number parameter
                actual_page_size = chunk
                chunk_number = int(request.GET.get('chunk_number', 0))
                actual_offset = offset + (chunk_number * chunk)
            else:
                # Regular pagination for non-progressive requests
                actual_page_size = page_size
                actual_offset = offset
                chunk_number = 0
            
            if search_query:
                cache_key = build_search_cache_key(search_query, user_type_filter, page, page_size, chunk, chunk_number).replace('users_search_', 'users_type_search_')
            else:
                if page_size > 100 and request.GET.get('chunk_number') is not None:
                    cache_key = f"users_type_{safe_user_type}_{page}_{page_size}_{chunk}_{chunk_number}"
                else:
                    print('no cache, page<100')
                    cache_key = f"users_type_{safe_user_type}_{page}_{page_size}"

            cache_key = versioned_cache_key(cache_key, "users")
            
            # Try to get from cache first
            cached_data = cache_manager.get(cache_key)
            if cached_data:
                try:
                    return Response(json.loads(cached_data), status=status.HTTP_200_OK)
                except (json.JSONDecodeError, TypeError):
                    pass
            
            if search_query:
                users_data, total_count = perform_meilisearch_users(
                    search_query,
                    user_type_filter,
                    actual_offset,
                    actual_page_size
                )
                if users_data is None:
                    users_data, total_count = perform_db_search_users(
                        search_query,
                        user_type_filter,
                        actual_offset,
                        actual_page_size
                    )

                total_count = total_count or 0
                total_pages = (total_count + page_size - 1) // page_size
                has_next = page < total_pages
                has_previous = page > 1
                response_data = {
                    'data': users_data,
                    'pagination': {
                        'current_page': page,
                        'page_size': page_size,
                        'total_count': total_count,
                        'total_pages': total_pages,
                        'has_next': has_next,
                        'has_previous': has_previous,
                        'next_page': page + 1 if has_next else None,
                        'previous_page': page - 1 if has_previous else None,
                        'search_query': search_query,
                        'user_type': user_type_filter,
                    }
                }
                try:
                    response_json = json.dumps(response_data, default=str)
                    cache_manager.set(cache_key, response_json, timeout=300)
                except Exception:
                    pass
                return Response(response_data, status=status.HTTP_200_OK)
            
            # Get total count for specific user_type using global variable (fast)
            total_count = get_user_type_count(user_type_filter) if user_type_filter else get_total_users_count()
            
            # Apply user_type filter
            user_filter = {}
            if user_type_filter:
                if user_type_filter == 'Old Users':
                    user_filter['user_type'] = None
                else:
                    user_filter['user_type'] = user_type_filter
            
            # Get paginated users with filters and optimized query
            users = User.objects.filter(**user_filter).only(
                'user_id', 'username', 'email', 'mobile_no', 'state', 'city', 
                'role', 'user_type', 'created_at', 'updated_at'
            ).order_by('-user_id')[actual_offset:actual_offset + actual_page_size]
            serializer = UserSerializer(users, many=True)
            
            # Calculate pagination info
            total_pages = (total_count + page_size - 1) // page_size
            has_next = page < total_pages
            has_previous = page > 1
            
            # Build response data
            response_data = {
                'data': serializer.data,
                'pagination': {
                    'current_page': page,
                    'page_size': page_size,
                    'total_count': total_count,
                    'total_pages': total_pages,
                    'has_next': has_next,
                    'has_previous': has_previous,
                    'next_page': page + 1 if has_next else None,
                    'previous_page': page - 1 if has_previous else None,
                    'user_type': user_type_filter,
                }
            }
            
            # Try to cache the result
            try:
                response_json = json.dumps(response_data, default=str)
                cache_manager.set(cache_key, response_json, timeout=300)
            except Exception:
                pass
            
            return Response(response_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @extend_schema(request=UserGetUserTypeAPIViewSerializer)
    def post(self, request):
        """POST method for backward compatibility - redirects to GET logic"""
        try:
            user_type = request.data.get('user_type')

            if not user_type:
                return Response(
                    {"error": "user_type is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Redirect to GET method with pagination
            # For backward compatibility, return all users without pagination
            user_filter = {'role': 'User'}
            if user_type == 'Old Users':
                user_filter['user_type'] = None
            else:
                user_filter['user_type'] = user_type
            
            users = User.objects.filter(**user_filter).only(
                'user_id', 'username', 'email', 'mobile_no', 'state', 'city', 
                'role', 'user_type', 'created_at', 'updated_at'
            ).order_by('-user_id')
            serializer = UserSerializer(users, many=True)
            
            return Response({
                'data': serializer.data,
                'pagination': {
                    'user_type': user_type,
                    'total_count': get_user_type_count(user_type)
                }
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

@method_decorator(csrf_exempt, name='dispatch')
class UserRetrieveUpdateDeleteAPIView(APIView):
    def get_object(self, pk):
        try:
            return User.objects.get(pk=pk)
        except User.DoesNotExist:
            return None



    def get(self, request, pk):
        try:
            user = self.get_object(pk)
            if not user:
                return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
            serializer = UsergetidSerializer(user)
            return Response(serializer.data)  
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        


    @extend_schema(request=UserSerializer)
    def put(self, request, pk):
        try:
            user = self.get_object(pk)
            if not user:
                return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
            old_role = user.role
            old_user_type = user.user_type
            serializer = UserSerializer(user, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                new_role = user.role
                new_user_type = user.user_type
                if old_role == 'User' and new_role != 'User':
                    update_total_users_count(increment=-1)
                    update_user_type_count(old_user_type, increment=-1)
                elif old_role != 'User' and new_role == 'User':
                    update_total_users_count(increment=1)
                    update_user_type_count(new_user_type, increment=1)
                elif old_role == 'User' and new_role == 'User' and old_user_type != new_user_type:
                    update_user_type_count(old_user_type, increment=-1)
                    update_user_type_count(new_user_type, increment=1)
                bump_cache_version("users")
                return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            user = self.get_object(pk)
            if not user:
                return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
            
            # Update global total users count and user_type count for deleted user with role='1'
            if user.role == 'User':
                update_total_users_count(increment=-1)
                update_user_type_count(user.user_type, increment=-1)

            user.delete()
            bump_cache_version("users")
            return Response({'message': 'user deleted successfully'})            
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class UserGetByIdentifierAPIView(APIView):
        
    def get_object(self, identifier): 
        try: 
            return User.objects.get(mobile_no=identifier) 
        except User.DoesNotExist: 
            try:
                return User.objects.get(email=identifier)
            except User.DoesNotExist:
                return None
    
    def get(self, request, identifier):
        try:
            user = self.get_object(identifier)
            if not user:
                return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)
            serializer = UserSerializer(user)
            return Response(serializer.data)  
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
        




@method_decorator(csrf_exempt, name='dispatch')
class UserChangePasswordAPIView(APIView):
    @extend_schema(request=PasswordChangeSerializer)    
    def put(self, request, pk):
        try:
            user = User.objects.get(pk=pk)
        except User.DoesNotExist:
            return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = PasswordChangeSerializer(data=request.data)
        if serializer.is_valid():
            new_password = serializer.validated_data['password']
            user.password = new_password  # Triggers save(), which hashes it if needed
            user.save()
            return Response({"message": "Password updated successfully."})
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)



@method_decorator(csrf_exempt, name='dispatch')
class UserLoginAPIView(APIView):
    @extend_schema(request=loginserializer)
    def post(self, request):
        identifier = request.data.get('identifier')
        password = request.data.get('password')
        fcm_token = request.data.get('fcm_token')

        print('identifier', identifier)
        print('password', password)
        if not identifier or not password:
            return Response({"error": "Please provide email/mobile and password."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            user = User.objects.get(email=identifier)
            print('user1', user)
        except User.DoesNotExist:
            try:
                user = User.objects.get(mobile_no=identifier)
                print('user2', user)
            except User.DoesNotExist:
                print('2')    
                return Response({"error": "Invalid Identifier."}, status=status.HTTP_401_UNAUTHORIZED)

        if not check_password(password, user.password):
            print('3')
            return Response({"error": "Invalid password."}, status=status.HTTP_401_UNAUTHORIZED)
        
        # if user.current_session_token:
        #         # Already logged in elsewhere                                   
        #         return Response({
        #             "status": "already_logged_in",
        #             "message": "You are already logged in on another device. Do you want to logout from that device and continue?",
        #             "fcm_token": fcm_token if fcm_token else None
        #         }, status=status.HTTP_409_CONFLICT)

        # Generate new session token (invalidate old device)
        session_token = str(uuid4())
        user.current_session_token = session_token

        if user.first_login is None:
            user.first_login = timezone.now()

        if fcm_token:
            user.fcm_token = fcm_token

        user.save(update_fields=["current_session_token", "fcm_token"])

        # Create loghistory entry
        loghistory.objects.create(user_id=user, login_time=timezone.now(), logout_time=None)

        return Response({
            "message": "Login successful",
            "user_id": user.user_id,
            "username": user.username,
            "session_token": session_token
        }, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name='dispatch')
class ForceLoginAPIView(APIView):
    @extend_schema(request=forceloginserializer)
    def post(self, request):
        identifier = request.data.get("identifier")
        fcm_token = request.data.get("fcm_token")
        try:            
            try:
                user = User.objects.get(email=identifier)
            except User.DoesNotExist:
                try:
                    user = User.objects.get(mobile_no=identifier)
                except User.DoesNotExist:
                    return Response({"error": "Invalid Identifier."}, status=status.HTTP_401_UNAUTHORIZED)
            new_token = str(uuid4())
            user.current_session_token = new_token
            if fcm_token:
                user.fcm_token = fcm_token
            user.save()
            
            last_login = loghistory.objects.filter(user_id=user, logout_time__isnull=True).last()
            if last_login:
                last_login.logout_time = timezone.now()
                last_login.save()
            
            # Create loghistory entry
            loghistory.objects.create(user_id=user, login_time=timezone.now(), logout_time=None)
            
            return Response({
                "message": "Login successful",
                "user_id": user.user_id,
                "username": user.username,
                "session_token": new_token
            }, status=status.HTTP_200_OK)
                    
        except User.DoesNotExist:
            return Response({"error": "User not found"}, status=status.HTTP_404_NOT_FOUND)


@method_decorator(csrf_exempt, name='dispatch')
class UserLogoutAPIView(APIView):
    @extend_schema(request=logoutserializer)
    def post(self, request):
        user_id = request.data.get("user_id")        
        if user_id:         
            try:
                user = User.objects.get(user_id=user_id)
                
                # Update logout time for the last login record
                last_login = loghistory.objects.filter(user_id=user, logout_time__isnull=True).last()
                if last_login:
                    last_login.logout_time = timezone.now()
                    last_login.save()
                
                user.current_session_token = None
                user.save(update_fields=["current_session_token"])
            except User.DoesNotExist:
                pass

            request.session.flush()
            return Response({"message": "Logout successful."}, status=status.HTTP_200_OK)

        return Response({"error": "No user is currently logged in."}, status=status.HTTP_400_BAD_REQUEST)






@method_decorator(csrf_exempt, name='dispatch')
class VendorAPIView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                vendor = Vendors.objects.get(pk=pk)
                serializer = VendorSerializer(vendor)
                return Response(serializer.data)
            else:
                vendors = Vendors.objects.all().order_by('-vendor_id')
                serializer = VendorSerializer(vendors, many=True)
                return Response(serializer.data)
        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=VendorSerializer)
    def post(self, request):
        try:           
            name = request.data.get('name')
            profession = request.data.get('profession')
            mobile = request.data.get('mobile')

            if Vendors.objects.filter(name=name, profession=profession, mobile=mobile).exists():
                return Response({'error': 'This vendor already exists.'}, status=status.HTTP_400_BAD_REQUEST)

            serializer = VendorSerializer(data=request.data)
            if serializer.is_valid():
                vendor = serializer.save()
                
                return Response({'message': 'Vendor created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=VendorSerializer)
    def put(self, request, pk):
        try:
            vendor_obj = Vendors.objects.get(pk=pk)
        except Vendors.DoesNotExist:
            return Response({'error': 'Vendors not found'}, status=status.HTTP_404_NOT_FOUND)


        deleted_ids = request.data.get('deleted_image_ids', '')
        deleted_ids = [int(i.strip()) for i in deleted_ids.split(',') if i.strip().isdigit()]
        

        for img_id in deleted_ids:
            try:
                image = VendorWorkImage.objects.get(id=img_id, vendor=vendor_obj)
                image_path = image.image.path

                if os.path.exists(image_path):
                    os.remove(image_path)
                image.delete()
            except VendorWorkImage.DoesNotExist:
                return Response(
                    {'error': f'Image with ID {img_id} not found for this Vendor.'},
                    status=status.HTTP_404_NOT_FOUND
                )
            except Exception as e:
                return Response(
                    {'error': f'Failed to delete image {img_id}: {str(e)}'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )
                
        serializer = VendorSerializer(vendor_obj, data=request.data, partial=True)

        if serializer.is_valid():
            serializer.save()

            # Handle new images
            new_images = request.FILES.getlist('new_work_images')
            for image in new_images:
                VendorWorkImage.objects.create(vendor=vendor_obj, image=image)

            return Response({'message': 'Vendor updated successfully', 'data': serializer.data}, status=200)
        else:            
            return Response(serializer.errors, status=400)





    def delete(self, request, pk):
        try:
            vendor = Vendors.objects.get(pk=pk)
            vendor.delete()
            return Response({'message': 'Vendor deleted successfully'})
        except Vendors.DoesNotExist:
            return Response({'error': 'Vendor not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)





@method_decorator(csrf_exempt, name='dispatch')
class UserCartView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                cart = user_cart.objects.get(pk=pk)
                serializer = user_cartSerializer(cart)
                return Response(serializer.data)
            else:
                carts = user_cart.objects.all().order_by('-cart_id')
                serializer = user_cartSerializer(carts, many=True)
                return Response(serializer.data)
        except user_cart.DoesNotExist:
            return Response({'error': 'Cart not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=user_cartSerializer)
    def post(self, request):        
        try:
            serializer = user_cartSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Cart created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=user_cartSerializer)
    def put(self, request, pk):
        try:
            cart = user_cart.objects.get(pk=pk)
            serializer = user_cartSerializer(cart, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Cart updated successfully', 'data': serializer.data})
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except user_cart.DoesNotExist:
            return Response({'error': 'Cart not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            cart = user_cart.objects.get(pk=pk)
            cart.delete()
            return Response({'message': 'Cart deleted successfully'})
        except user_cart.DoesNotExist:
            return Response({'error': 'Cart not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class BestDealsView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                deal = best_deals.objects.get(pk=pk)
                serializer = best_dealsSerializer(deal)
                return Response(serializer.data)
            else:
                deals = best_deals.objects.all().order_by('-deal_id')
                serializer = best_dealsSerializer(deals, many=True)
                return Response(serializer.data)
        except best_deals.DoesNotExist:
            return Response({'error': 'Deal not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=best_dealsSerializer)
    def post(self, request):        
        try:
            serializer = best_dealsSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Deal created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=best_dealsSerializer)
    def put(self, request, pk):
        try:
            deal = best_deals.objects.get(pk=pk)
            serializer = best_dealsSerializer(deal, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Deal updated successfully', 'data': serializer.data})
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except best_deals.DoesNotExist:
            return Response({'error': 'Deal not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            deal = best_deals.objects.get(pk=pk)
            deal.delete()
            return Response({'message': 'Deal deleted successfully'})
        except best_deals.DoesNotExist:
            return Response({'error': 'Deal not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

def build_consultant_req_cache_key(search_query, interest_filter, page, page_size, chunk, chunk_number):
    safe_search = re.sub(r'[^A-Za-z0-9_]+', '_', (search_query or '').strip().lower()) if search_query else 'all'
    safe_interest = re.sub(r'[^A-Za-z0-9_]+', '_', (interest_filter or '').strip().lower()) if interest_filter else 'all'
    return f"consultant_req_search_{safe_search}_{safe_interest}_{page}_{page_size}_{chunk}_{chunk_number}"


def perform_meilisearch_consultant_req(search_query, interest_filter, actual_offset, actual_page_size):
    index = get_meilisearch_consultant_index()
    if not index:
        return None, None

    filter_clauses = []
    if interest_filter:
        filter_clauses.append(f'interested_on = "{interest_filter}"')

    options = {
        'filter': filter_clauses if filter_clauses else None,
        'attributesToRetrieve': MEILI_CONSULTANT_DISPLAYED,
        'offset': actual_offset,
        'limit': min(max(actual_page_size, 20) * 5, 1000),
        'matchingStrategy': 'all' if len(re.findall(r'\w+', search_query)) > 1 else 'last',
    }

    try:
        search_result = index.search(search_query, options)
        hits = search_result.get('hits', [])
        total_count = search_result.get('estimatedTotalHits') or search_result.get('nbHits') or len(hits)
        return hits[:actual_page_size], total_count
    except Exception:
        return None, None


def perform_db_search_consultant_req(search_query, interest_filter, actual_offset, actual_page_size):
    queryset = consultant_req.objects.all().order_by('-request_id')
    
    if interest_filter:
        queryset = queryset.filter(interested_on__iexact=interest_filter)
    
    if search_query:
        search_q = (
            Q(interested_on__icontains=search_query) |
            Q(user_id__first_name__icontains=search_query) |
            Q(user_id__last_name__icontains=search_query) |
            Q(user_id__mobile_no__icontains=search_query) |
            Q(user_id__email__icontains=search_query)
        )
        queryset = queryset.filter(search_q)

    total_count = queryset.count()
    objs = queryset.select_related('user_id').order_by('-created_at')[actual_offset:actual_offset + actual_page_size]
    serializer = consultant_reqSerializer(objs, many=True)
    return serializer.data, total_count


@method_decorator(csrf_exempt, name='dispatch')
class ConsultantReqView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                req = consultant_req.objects.get(pk=pk)
                serializer = consultant_reqSerializer(req)
                return Response(serializer.data)
            
            # Get pagination parameters
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            chunk = int(request.GET.get('chunk', 100))
            offset = (page - 1) * page_size
            
            # Get filtering parameters
            interest_filter = request.GET.get('interested_on', '')
            search_query = normalize_search_query(request.GET.get('search_query') or request.GET.get('search') or '')
            
            # Validate page_size
            allowed_page_sizes = [10, 20, 30, 40, 50, 100, 500, 1000, 5000]
            if page_size not in allowed_page_sizes:
                page_size = 20
            
            if page_size > 100 and request.GET.get('chunk_number') is not None:
                actual_page_size = chunk
                chunk_number = int(request.GET.get('chunk_number', 0))
                actual_offset = offset + (chunk_number * chunk)
            else:
                actual_page_size = page_size
                actual_offset = offset
                chunk_number = 0

            # Determine cache key
            cache_key = build_consultant_req_cache_key(search_query, interest_filter, page, page_size, chunk, chunk_number)
            
            # Try to get from cache
            cached_data = cache_manager.get(cache_key)
            if cached_data:
                try:
                    return Response(json.loads(cached_data), status=status.HTTP_200_OK)
                except (json.JSONDecodeError, TypeError):
                    pass

            # Perform search
            if search_query:
                data, total_count = perform_meilisearch_consultant_req(
                    search_query, interest_filter, actual_offset, actual_page_size
                )
                if data is None:
                    data, total_count = perform_db_search_consultant_req(
                        search_query, interest_filter, actual_offset, actual_page_size
                    )
            else:
                data, total_count = perform_db_search_consultant_req(
                    '', interest_filter, actual_offset, actual_page_size
                )

            total_pages = (total_count + page_size - 1) // page_size
            has_next = page < total_pages
            has_previous = page > 1
            
            response_data = {
                'data': data,
                'pagination': {
                    'current_page': page,
                    'page_size': page_size,
                    'total_count': total_count,
                    'total_pages': total_pages,
                    'has_next': has_next,
                    'has_previous': has_previous,
                    'next_page': page + 1 if has_next else None,
                    'previous_page': page - 1 if has_previous else None,
                    'search_query': search_query,
                    'interested_on': interest_filter,
                }
            }
            
            # Cache the result
            try:
                response_json = json.dumps(response_data, default=str)
                cache_manager.set(cache_key, response_json, timeout=300)
            except Exception:
                pass
            
            return Response(response_data, status=status.HTTP_200_OK)

        except consultant_req.DoesNotExist:
            return Response({'error': 'Request not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @extend_schema(request=consultant_reqSerializer)
    def post(self, request):       
        try:
            serializer = consultant_reqSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Request created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=consultant_reqSerializer)
    def put(self, request, pk):
        try:
            req = consultant_req.objects.get(pk=pk)
            serializer = consultant_reqSerializer(req, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Request updated successfully', 'data': serializer.data})
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except consultant_req.DoesNotExist:
            return Response({'error': 'Request not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            req = consultant_req.objects.get(pk=pk)
            req.delete()
            return Response({'message': 'Request deleted successfully'})
        except consultant_req.DoesNotExist:
            return Response({'error': 'Request not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class GetUserVendor(APIView):
    def get(self, request, user_id):
        try:
            vendor = Vendors.objects.filter(user_id=user_id).first()
            if vendor:
                serializer = VendorSerializer(vendor)
                return Response(serializer.data)
            else:
                return Response({}, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class GetUserCart(APIView):
    def get(self, request, user_id):
        try:
            cart = user_cart.objects.filter(user_id=user_id)
            serializer = user_cartSerializer(cart, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class GetUserDeals(APIView):
    def get(self, request, user_id):
        try:
            deal = best_deals.objects.filter(user_id=user_id)
            serializer = best_dealsSerializer(deal, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class GetConsultantReq(APIView):
    def get(self, request, user_id):
        try:
            reqs = consultant_req.objects.filter(user_id=user_id)
            serializer = consultant_reqSerializer(reqs, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class ChatMessageView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                message = ChatMessage.objects.get(pk=pk)
                serializer = ChatMessageSerializer(message)
                return Response(serializer.data)
            else:
                messages = ChatMessage.objects.all().order_by('-chatid')
                serializer = ChatMessageSerializer(messages, many=True)
                return Response(serializer.data)
        except ChatMessage.DoesNotExist:
            return Response({'error': 'Message not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=ChatMessageSerializer)
    def post(self, request):
        try:
            serializer = ChatMessageSerializer(data=request.data)
            if serializer.is_valid():
                chat_rec = serializer.save()
                property_rec = Property.objects.get(property_id=chat_rec.property_id)
                # create linked notification
                notifications.objects.create(
                    message_sender=chat_rec.user_id,
                    message_receiver=chat_rec.receiver,
                    property_id=chat_rec.property_id,
                    property_type=property_rec.type,
                    notification_type="Chat",
                    message=f"New message came from {chat_rec.user_id.username} on property "
                            f"{chat_rec.property_id.property_name if chat_rec.property_id.property_name else chat_rec.property_id.property_id}",
                    action_from_table="ChatMessage", 
                    action_tbl_id=str(chat_rec.pk)
                )



                return Response({'message': 'Message created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=ChatMessageSerializer)
    def put(self, request, pk):
        try:
            message = ChatMessage.objects.get(pk=pk)
            serializer = ChatMessageSerializer(message, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Message updated successfully', 'data': serializer.data})
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except ChatMessage.DoesNotExist:
            return Response({'error': 'Message not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            message = ChatMessage.objects.get(pk=pk)
            message.delete()
            return Response({'message': 'Message deleted successfully'})
        except ChatMessage.DoesNotExist:
            return Response({'error': 'Message not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class Enquiry_FormView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                message = Enquiry_Form.objects.get(pk=pk)
                serializer = Enquiry_FormSerializer(message)
                return Response(serializer.data)
            else:
                messages = Enquiry_Form.objects.all().order_by('-enqid')
                serializer = Enquiry_FormSerializer(messages, many=True)
                return Response(serializer.data)
        except Enquiry_Form.DoesNotExist:
            return Response({'error': 'Enquiry not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @extend_schema(request=Enquiry_FormSerializer)
    def post(self, request):
        try:
            serializer = Enquiry_FormSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Enquiry created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=Enquiry_FormSerializer)
    def put(self, request, pk):
        try:
            message = Enquiry_Form.objects.get(pk=pk)
            serializer = Enquiry_FormSerializer(message, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Enquiry updated successfully', 'data': serializer.data})
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Enquiry_Form.DoesNotExist:
            return Response({'error': 'Enquiry not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            message = Enquiry_Form.objects.get(pk=pk)
            message.delete()
            return Response({'message': 'Enquiry deleted successfully'})
        except Enquiry_Form.DoesNotExist:
            return Response({'error': 'Enquiry not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        


@method_decorator(csrf_exempt, name='dispatch')
class Activity_TblView_old(APIView):
    NOTIFICATION_CONFIG = {
        "Call": ("New Call Interest", "{user} showed call interest in your property {property}.", "Property-Activity-Call"),
        "Liked": ("Your Property Got a Like", "{user} liked your property {property}.", "Property-Activity-Liked"),
        "Location": ("Property Location Viewed", "{user} checked the location of your property {property}.", "Property-Activity-Location"),
        "Enquiry": ("New Property Enquiry", "{user} enquired about your property {property}.", "Property-Activity-Enquiry"),
        "Description": ("Property Description Viewed", "{user} viewed the description of your property {property}.", "Property-Activity-Description"),
        "Chat": ("New Chat Message", "{user} sent you a message about your property {property}.", "Property-Activity-Chat"),
    }

   

    def get(self, request, pk=None):
        try:

            # Get activity by log_id
            if pk:
                act = activity_tbl.objects.get(pk=pk)
                serializer = activity_tblSerializer(act)

                return Response({
                    'count': 1,
                    'data': serializer.data
                }, status=status.HTTP_200_OK)

            # Base queryset
            act = activity_tbl.objects.all()

            # Filter by property_id
            property_id = request.query_params.get('property_id')
            if property_id:
                act = act.filter(property_id_id=property_id)

            # Filter by property_by
            property_by = request.query_params.get('property_by')
            if property_by:
                act = act.filter(property_by_id=property_by)

            # Filter by user_id
            user_id = request.query_params.get('user_id')
            if user_id:
                act = act.filter(user_id_id=user_id)

            # Filter by ad_property
            ad_property = request.query_params.get('ad_property')
            if ad_property:
                act = act.filter(ad_property_id=ad_property)

            # Filter by bank_auction_property
            bank_auction_property = request.query_params.get('bank_auction_property')
            if bank_auction_property:
                act = act.filter(bank_auction_property_id=bank_auction_property)
            

            # Latest activities first
            act = act.order_by('-log_id')

            count = act.count()

            serializer = activity_tblSerializer(act, many=True)

            return Response({
                'count': count,
                'data': serializer.data
            }, status=status.HTTP_200_OK)

        except activity_tbl.DoesNotExist:
            return Response(
                {'error': 'Activity not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


    @extend_schema(request=activity_tblSerializer)
    def post(self, request):
        from django.db import transaction
        from django.db.models import F
        from django.core.exceptions import ValidationError
        from notifications import send_fcm_notification

        user = User.objects.filter(pk=request.data.get('user_id')).first()
        if user is None:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
        source = request.data.get('property_source', 'Property')
        sources = {
            'Property': (Property, 'property_id'),
            'BankAuctionProperty': (BankAuctionProperty, 'bank_auction_property'),
            'AdProperty': (AdProperty, 'ad_property'),
        }
        if source not in sources:
            return Response({'error': 'Invalid property_source'}, status=status.HTTP_400_BAD_REQUEST)
        model, field = sources[source]
        prop_pk = request.data.get(field)
        if prop_pk is None:
            return Response({'error': f'{field} is required'}, status=status.HTTP_400_BAD_REQUEST)
        prop = model.objects.select_related('user_id').filter(pk=prop_pk).first()
        if prop is None:
            return Response({'error': 'Property not found'}, status=status.HTTP_404_NOT_FOUND)
        if prop.user_id is None:
            return Response({'error': 'Property has no assigned owner'}, status=status.HTTP_400_BAD_REQUEST)
        activity_type = request.data.get('activity_type')
        if activity_type not in self.NOTIFICATION_CONFIG:
            return Response({'error': 'Invalid activity_type', 'allowed': list(self.NOTIFICATION_CONFIG)}, status=status.HTTP_400_BAD_REQUEST)

        owner = prop.user_id
        title, template, target = self.NOTIFICATION_CONFIG[activity_type]
        username = user.username or (f'{user.first_name} {user.last_name}'.strip()) or f'User #{user.pk}'
        property_name = (getattr(prop, 'property_name', None) or getattr(prop, 'bank_name', None) or f'{source} #{prop.pk}')
        body = template.format(user=username, property=property_name)

        # Never accept property_by from the caller: it must be the property's owner.
        payload = request.data.copy()
        payload['user_id'] = user.pk
        payload['property_source'] = source
        for key in ('property_id', 'bank_auction_property', 'ad_property'):
            payload.pop(key, None)
        payload[field] = prop.pk
        payload['property_by'] = owner.pk
        payload['activity_type'] = activity_type

        with transaction.atomic():
            # Existing behavior: one row per user/property/activity; repeat events update timestamp.
            act = activity_tbl.objects.select_for_update().filter(
                user_id=user, property_source=source, **{field: prop}, activity_type=activity_type
            ).first()
            if act:
                act.updated_at = timezone.now()
                act.save(update_fields=['updated_at'])
                created = False
            else:
                serializer = activity_tblSerializer(data=payload)
                serializer.is_valid(raise_exception=True)
                act = serializer.save()
                created = True

            # Keep the previous semantics: create an in-app notification only for new activities.
            if created and owner.pk != user.pk:
                notifications.objects.create(
                    message_sender=user,
                    message_receiver=owner,
                    property_source=source,
                    **{field: prop},
                    property_type=getattr(prop, 'type', None) or getattr(prop, 'property_type', None),
                    notification_type=activity_type,
                    message=body,
                    action_from_table='activity_tbl',
                    action_tbl_id=str(act.pk),
                )

            if owner.pk != user.pk:
                token = owner.fcm_token
                activity_id = act.pk
                property_id = prop.pk
                def push_after_commit():
                    send_fcm_notification(
                        fcm_token=token,
                        title=title,
                        body=body,
                        target=target,
                        data={'property_id': str(property_id), 'property_source': source, 'activity_id': str(activity_id), 'activity_type': activity_type},
                    )
                transaction.on_commit(push_after_commit)

        return Response(
            {'message': 'Activity created' if created else 'Activity updated', 'data': activity_tblSerializer(act).data},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    # @extend_schema(request=activity_tblSerializer)
    # def put(self, request, pk):
    #     act = get_object_or_404(activity_tbl, pk=pk)
    #     # Prevent changing the activity's ownership/identity through this endpoint.
    #     protected = {'user_id', 'property_id', 'bank_auction_property', 'ad_property', 'property_source', 'property_by', 'activity_type'}
    #     if protected.intersection(request.data.keys()):
    #         return Response({'error': 'Activity identity fields cannot be changed'}, status=status.HTTP_400_BAD_REQUEST)
    #     serializer = activity_tblSerializer(act, data=request.data, partial=True)
    #     serializer.is_valid(raise_exception=True)
    #     serializer.save()
    #     return Response({'message': 'Activity updated', 'data': serializer.data})


    @extend_schema(request=activity_tblSerializer)
    def put(self, request, pk=None):
        try:
            if 'log_ids' in request.data and 'seen_status' in request.data:

                log_ids = request.data.get('log_ids')
                seen_status = request.data.get('seen_status')

                if not isinstance(log_ids, list) or not log_ids:
                    return Response(
                        {'error': 'log_ids must be a non-empty list'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                if not isinstance(seen_status, bool):
                    return Response(
                        {'error': 'seen_status must be True or False'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                updated_count = activity_tbl.objects.filter(
                    log_id__in=log_ids
                ).update(seen_status=seen_status)

                return Response({
                    'message': 'Seen status updated successfully',
                    'updated_count': updated_count,
                    'log_ids': log_ids,
                    'seen_status': seen_status
                }, status=status.HTTP_200_OK)

            else:
                act = get_object_or_404(activity_tbl, pk=pk)

                protected = {
                    'user_id', 'property_id', 'bank_auction_property',
                    'ad_property', 'property_source', 'property_by',
                    'activity_type'
                }

                if protected.intersection(request.data.keys()):
                    return Response(
                        {'error': 'Activity identity fields cannot be changed'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                serializer = activity_tblSerializer(
                    act, data=request.data, partial=True
                )

                serializer.is_valid(raise_exception=True)
                serializer.save()

                return Response({
                    'message': 'Activity updated',
                    'data': serializer.data
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )






    def delete(self, request, pk):
        act = get_object_or_404(activity_tbl, pk=pk)
        act.delete()
        return Response({'message': 'Activity deleted'})


@method_decorator(csrf_exempt, name='dispatch')
class Activity_TblView(APIView):

    NOTIFICATION_CONFIG = {
        "Call": ("New Call Interest", "{user} showed call interest in your property {property}.", "Property-Activity-Call"),
        "Liked": ("Your Property Got a Like", "{user} liked your property {property}.", "Property-Activity-Liked"),
        "Location": ("Property Location Viewed", "{user} checked the location of your property {property}.", "Property-Activity-Location"),
        "Enquiry": ("New Property Enquiry", "{user} enquired about your property {property}.", "Property-Activity-Enquiry"),
        "Description": ("Property Description Viewed", "{user} viewed the description of your property {property}.", "Property-Activity-Description"),
        "Chat": ("New Chat Message", "{user} sent you a message about your property {property}.", "Property-Activity-Chat"),
    }

    # Navigation paths for different property types
    PUSH_PATHS = {
        'Property': '/viewlistpage/{}',
        'AdProperty': '/project-total-clicks/{}',
        'BankAuctionProperty': '/bank-viewlistpage/{}',
    }

    def get(self, request, pk=None):
        try:
            if pk:
                act = activity_tbl.objects.get(pk=pk)
                serializer = activity_tblSerializer(act)

                return Response({
                    'count': 1,
                    'data': serializer.data
                }, status=status.HTTP_200_OK)

            act = activity_tbl.objects.all()

            property_id = request.query_params.get('property_id')
            if property_id:
                act = act.filter(property_id_id=property_id)

            property_by = request.query_params.get('property_by')
            if property_by:
                act = act.filter(property_by_id=property_by)

            user_id = request.query_params.get('user_id')
            if user_id:
                act = act.filter(user_id_id=user_id)

            ad_property = request.query_params.get('ad_property')
            if ad_property:
                act = act.filter(ad_property_id=ad_property)

            bank_auction_property = request.query_params.get('bank_auction_property')
            if bank_auction_property:
                act = act.filter(bank_auction_property_id=bank_auction_property)

            act = act.order_by('-log_id')
            count = act.count()
            serializer = activity_tblSerializer(act, many=True)

            return Response({
                'count': count,
                'data': serializer.data
            }, status=status.HTTP_200_OK)

        except activity_tbl.DoesNotExist:
            return Response(
                {'error': 'Activity not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @extend_schema(request=activity_tblSerializer)
    def post(self, request):
        from django.db import transaction
        from notifications import send_fcm_notification
        from uuid import uuid4

        user = User.objects.filter(
            pk=request.data.get('user_id')
        ).first()

        if user is None:
            return Response(
                {'error': 'User not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        source = request.data.get('property_source', 'Property')

        sources = {
            'Property': (Property, 'property_id'),
            'BankAuctionProperty': (BankAuctionProperty, 'bank_auction_property'),
            'AdProperty': (AdProperty, 'ad_property'),
        }

        if source not in sources:
            return Response(
                {'error': 'Invalid property_source'},
                status=status.HTTP_400_BAD_REQUEST
            )

        model, field = sources[source]
        prop_pk = request.data.get(field)

        if prop_pk is None:
            return Response(
                {'error': f'{field} is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        prop = model.objects.select_related('user_id').filter(
            pk=prop_pk
        ).first()

        if prop is None:
            return Response(
                {'error': 'Property not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        if prop.user_id is None:
            return Response(
                {'error': 'Property has no assigned owner'},
                status=status.HTTP_400_BAD_REQUEST
            )

        activity_type = request.data.get('activity_type')

        if activity_type not in self.NOTIFICATION_CONFIG:
            return Response({
                'error': 'Invalid activity_type',
                'allowed': list(self.NOTIFICATION_CONFIG)
            }, status=status.HTTP_400_BAD_REQUEST)

        owner = prop.user_id

        title, template, target = self.NOTIFICATION_CONFIG[activity_type]

        username = (
            user.username
            or f'{user.first_name} {user.last_name}'.strip()
            or f'User #{user.pk}'
        )

        property_name = (
            getattr(prop, 'property_name', None)
            or getattr(prop, 'bank_name', None)
            or f'{source} #{prop.pk}'
        )

        body = template.format(
            user=username,
            property=property_name
        )

        # Prepare activity payload
        payload = request.data.copy()
        payload['user_id'] = user.pk
        payload['property_source'] = source

        for key in (
            'property_id',
            'bank_auction_property',
            'ad_property'
        ):
            payload.pop(key, None)

        payload[field] = prop.pk
        payload['property_by'] = owner.pk
        payload['activity_type'] = activity_type

        with transaction.atomic():

            # Maintain only ONE activity row for each user/property/activity type.
            act = activity_tbl.objects.select_for_update().filter(
                user_id=user,
                property_source=source,
                **{field: prop},
                activity_type=activity_type
            ).first()

            if act:
                # Existing activity: update timestamp instead of creating duplicate.
                act.updated_at = timezone.now()
                act.save(update_fields=['updated_at'])
                created = False

            else:
                serializer = activity_tblSerializer(data=payload)
                serializer.is_valid(raise_exception=True)
                act = serializer.save()
                created = True

            # Create in-app notification only for a newly created activity.
            if created and owner.pk != user.pk:
                notifications.objects.create(
                    message_sender=user,
                    message_receiver=owner,
                    property_source=source,
                    **{field: prop},
                    property_type=(
                        getattr(prop, 'type', None)
                        or getattr(prop, 'property_type', None)
                    ),
                    notification_type=activity_type,
                    message=body,
                    action_from_table='activity_tbl',
                    action_tbl_id=str(act.pk),
                )

            # IMPORTANT:
            # Send push notification for EVERY genuine POST,
            # even when the activity row already exists.
            if owner.pk != user.pk:

                token = owner.fcm_token
                activity_id = act.pk
                property_id = prop.pk

                path = self.PUSH_PATHS[source].format(property_id)
                notification_id = str(uuid4())

                def push_after_commit():
                    send_fcm_notification(
                        fcm_token=token,
                        title=title,
                        body=body,
                        target=target,
                        data={
                            'url': path,
                            'path': path,
                            'target': target,
                            'notification_type': 'property_activity',
                            'notification_id': notification_id,
                            'owner_id': str(owner.pk),
                            'property_id': str(property_id),
                            'property_source': source,
                            'activity_id': str(activity_id),
                            'activity_type': activity_type,
                            field: str(property_id),
                        },
                    )

                transaction.on_commit(push_after_commit)

        return Response(
            {
                'message': (
                    'Activity created' if created
                    else 'Activity updated'
                ),
                'data': activity_tblSerializer(act).data
            },
            status=(
                status.HTTP_201_CREATED if created
                else status.HTTP_200_OK
            )
        )

    @extend_schema(request=activity_tblSerializer)
    def put(self, request, pk=None):
        try:
            if 'log_ids' in request.data and 'seen_status' in request.data:

                log_ids = request.data.get('log_ids')
                seen_status = request.data.get('seen_status')

                if not isinstance(log_ids, list) or not log_ids:
                    return Response(
                        {'error': 'log_ids must be a non-empty list'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                if not isinstance(seen_status, bool):
                    return Response(
                        {'error': 'seen_status must be True or False'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                updated_count = activity_tbl.objects.filter(
                    log_id__in=log_ids
                ).update(seen_status=seen_status)

                return Response({
                    'message': 'Seen status updated successfully',
                    'updated_count': updated_count,
                    'log_ids': log_ids,
                    'seen_status': seen_status
                }, status=status.HTTP_200_OK)

            else:
                act = get_object_or_404(activity_tbl, pk=pk)

                protected = {
                    'user_id', 'property_id', 'bank_auction_property',
                    'ad_property', 'property_source', 'property_by',
                    'activity_type'
                }

                if protected.intersection(request.data.keys()):
                    return Response(
                        {'error': 'Activity identity fields cannot be changed'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                serializer = activity_tblSerializer(
                    act, data=request.data, partial=True
                )

                serializer.is_valid(raise_exception=True)
                serializer.save()

                return Response({
                    'message': 'Activity updated',
                    'data': serializer.data
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def delete(self, request, pk):
        act = get_object_or_404(activity_tbl, pk=pk)
        act.delete()
        return Response({'message': 'Activity deleted'})


@method_decorator(csrf_exempt, name='dispatch')     
class UserUnreadNotificationsAPI(APIView):
    def get(self, request, user_id):
        try:            
            unread_notifications_liked = notifications.objects.filter(message_receiver_id=user_id, notification_type="Liked", is_read=False).order_by('-created_at')        
            unread_count_liked = unread_notifications_liked.count()            
            liked_serializer = notificationsSerializer(unread_notifications_liked, many=True)

            unread_notifications_chat = notifications.objects.filter(message_receiver_id=user_id, notification_type="Chat", is_read=False).order_by('-created_at')        
            unread_count_chat= unread_notifications_chat.count()            
            chat_serializer = notificationsSerializer(unread_notifications_chat, many=True)

            unread_notifications_newprop = notifications.objects.filter(message_receiver_id=user_id, notification_type="general", is_read=False).order_by('-created_at')        
            unread_count_newprop = unread_notifications_newprop.count()            
            newprop_serializer = notificationsSerializer(unread_notifications_newprop, many=True)

            return Response({
                "unread_count_liked": unread_count_liked,
                "notifications_liked": liked_serializer.data,

                "unread_count_chat": unread_count_chat,
                "notifications_chat": chat_serializer.data,

                "unread_count_newprop": unread_count_newprop,
                "notifications_newprop": newprop_serializer.data
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class MarkAsReadAPI(APIView):
    @extend_schema(request=markAsReadSerializer)
    def post(self, request):
        try:
            notification_id = request.data.get("notification_id")
            user_id = request.data.get("message_receiver")
            notification_type = request.data.get("notification_type")

            if notification_id:  
                # mark single notification
                unread_notifications = notifications.objects.filter(
                    pk=notification_id
                )
                if not unread_notifications.exists():
                    return Response({"error": "Notification not found"}, status=status.HTTP_404_NOT_FOUND)

                unread_notifications.update(is_read=True)
                serializer = notificationsSerializer(unread_notifications.first())
                return Response({
                    "message": "Notification marked as read",
                    "notification": serializer.data
                }, status=status.HTTP_200_OK)

            elif user_id:  
                # mark all for user
                unread_notifications = notifications.objects.filter(message_receiver_id=user_id, notification_type=notification_type, is_read=False)
                unread_notifications.update(is_read=True)
                serializer = notificationsSerializer(unread_notifications, many=True)
                return Response({
                    "message": "All notifications marked as read",
                    "notifications": serializer.data
                }, status=status.HTTP_200_OK)

            else:
                return Response({"error": "Provide notification_id or user_id"}, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class NotificationActionAPI(APIView):
    def get(self, request, pk):
        try:
            notification_det = notifications.objects.get(pk=pk)

            table_name = notification_det.action_from_table   # e.g., "ChatMessage"
            action_id = notification_det.action_tbl_id        # e.g., "5"


            if not table_name or not action_id:
                return Response({"error": "Notification missing action details"}, status=status.HTTP_400_BAD_REQUEST)

            # Dynamically load model class (assumes models are imported in current namespace)
            model_class = globals().get(table_name)
            serializer_class = globals().get(f"{table_name}Serializer")

            if not model_class or not serializer_class:
                return Response({"error": f"Model/Serializer not found for {table_name}"}, status=status.HTTP_400_BAD_REQUEST)
            

            obj = model_class.objects.get(pk=action_id)
            serializer = serializer_class(obj)

            return Response(serializer.data, status=status.HTTP_200_OK)

        except notifications.DoesNotExist:
            return Response({"error": "Notification not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class ActivitiesByPropertyOwner(APIView):
    def get(self, request, user_id):
        activities = activity_tbl.objects.filter(property_by_id=user_id)
        serializer = activity_tblSerializer(activities, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    


    
    
def update_user_features(user_id, data, user_type):
    boolean_fields = [
        'buyer_no_unlimited',
        'no_of_properties_unlimited',
        'no_of_liked_data_unlimited',
        'matching_enquiry_unlimited'
    ]

    bigint_fields = [
        'buyer_no',
        'no_of_properties',
        'no_of_liked_data',
        'matching_enquiry'
    ]

    try:
        user_instance = User.objects.get(user_id=user_id)
    except User.DoesNotExist:
        return  # Or handle it accordingly
    

    features, _ = UserFeatures.objects.get_or_create(user_id=user_instance, user_type = user_type)

    for field in boolean_fields:
        new_value = data.get(field)
        if new_value is not None and str(new_value).lower() == 'true' and not getattr(features, field):
            setattr(features, field, True)

    for field in bigint_fields:
        new_value = data.get(field)
        if new_value:
            current_value = getattr(features, field) or 0
            setattr(features, field, current_value + int(new_value))

    features.save()



@method_decorator(csrf_exempt, name='dispatch')
class Sub_UserFreePlansView(APIView):
    @extend_schema(request=sub_userSerializer)
    def post(self, request):
        try:
            data = request.data.copy()
            user_id = data.get('user_id')
            plan_name = data.get('plan_name')  # Should be 'Free'            

            if plan_name != 'Free':
                return Response({'error': 'Only Free plan subscription is allowed in this view.'}, status=400)

            try:
                user_data = User.objects.get(user_id=user_id)
            except User.DoesNotExist:
                return Response({'error': 'User not found'}, status=404)

            # Get all Free plans
            free_plans = subAdminplans.objects.filter(plan_name='Free')
            created_plans = []

            now = timezone.now()
            

            for plan in free_plans:
                user_type = plan.user_type
                
                if sub_user.objects.filter(user_id=user_id, user_type=user_type, plan_name='Free', status=True).exists():
                    continue
            
                if plan.trial_days:
                    expired_date = now + relativedelta(days=int(plan.trial_days)) + timedelta(hours=5, minutes=30)
                else:
                    expired_date = None

                sub_user_data = {
                    'user_id': user_id,
                    'plan_name': 'Free',
                    'user_type': user_type,
                    'charges': plan.charges,
                    'reward_amount': 0,
                    'pay_amount': 0,
                    'buyer_no_unlimited': plan.buyer_no_unlimited,
                    'buyer_no': plan.buyer_no,
                    'no_of_properties_unlimited': plan.no_of_properties_unlimited,
                    'no_of_liked_data_unlimited': plan.no_of_liked_data_unlimited,
                    'matching_enquiry_unlimited': plan.matching_enquiry_unlimited,
                    'no_of_properties': plan.no_of_properties,
                    'no_of_liked_data': plan.no_of_liked_data,
                    'matching_enquiry': plan.matching_enquiry,
                    'expired_date': expired_date,
                    'sub_type': 'New',
                    'status': True
                }

                serializer = sub_userSerializer(data=sub_user_data)
                if serializer.is_valid():
                    serializer.save()
                    update_user_features(user_id, sub_user_data, user_type)
                    created_plans.append(user_type)
                else:
                    print(f"Validation error for user_type '{user_type}': {serializer.errors}")

            if created_plans:
                return Response({'message': f"Free plans created for: {created_plans}"}, status=201)
            else:
                return Response({'message': 'No new free plans created. Possibly already subscribed.'}, status=200)

        except Exception as e:
            return Response({'error': str(e)}, status=500)
        





@method_decorator(csrf_exempt, name='dispatch')
class Sub_UserPlanByIdView(APIView):
    @extend_schema(request=sub_userSerializer)
    def post(self, request):
        try:
            data = request.data.copy()
            user_id = data.get('user_id')
            plan_id = data.get('plan_id')

            if not user_id or not plan_id:
                return Response({'error': 'user_id and plan_id are required'}, status=status.HTTP_400_BAD_REQUEST)

            try:
                user_data = User.objects.get(user_id=user_id)
            except User.DoesNotExist:
                return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

            # Get the specific plan by plan_id
            try:
                plan = subAdminplans.objects.get(plan_id=plan_id)
            except subAdminplans.DoesNotExist:
                return Response({'error': 'Plan not found'}, status=status.HTTP_404_NOT_FOUND)

            user_type = plan.user_type
            trial_days = plan.trial_days

            # Check if user already has this plan active
            if sub_user.objects.filter(user_id=user_id, user_type=user_type, plan_name=plan.plan_name, status=True).exists():
                return Response({'message': 'User already has this plan'}, status=status.HTTP_400_BAD_REQUEST)

            now = timezone.now()
            expired_date = now + relativedelta(days=int(trial_days)) + timedelta(hours=5, minutes=30)

            sub_user_data = {
                'user_id': user_id,
                'plan_name': plan.plan_name,
                'user_type': user_type,
                'charges': plan.charges,
                'reward_amount': 0,
                'pay_amount': 0,
                'buyer_no_unlimited': plan.buyer_no_unlimited,
                'buyer_no': plan.buyer_no,
                'no_of_properties_unlimited': plan.no_of_properties_unlimited,
                'no_of_liked_data_unlimited': plan.no_of_liked_data_unlimited,
                'matching_enquiry_unlimited': plan.matching_enquiry_unlimited,
                'no_of_properties': plan.no_of_properties,
                'no_of_liked_data': plan.no_of_liked_data,
                'matching_enquiry': plan.matching_enquiry,
                'expired_date': expired_date,
                'sub_type': 'New',
                'status': True
            }

            serializer = sub_userSerializer(data=sub_user_data)
            if serializer.is_valid():
                serializer.save()
                update_user_features(user_id, sub_user_data, user_type)
                return Response({'message': f"Plan subscribed successfully for user_type: {user_type}"}, status=status.HTTP_201_CREATED)
            else:
                return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class Sub_UserView(APIView):    
    def get(self, request, pk=None):
        try:
            if pk:
                sub = sub_user.objects.get(pk=pk)
                serializer = sub_userSerializer(sub)
            else:
                sub = sub_user.objects.all().order_by('-sub_id')
                serializer = sub_userSerializer(sub, many=True)
            return Response(serializer.data)
        except sub_user.DoesNotExist:
            return Response({'error': 'Sub User not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=sub_userSerializer)
    def post(self, request):
        try:

            data = request.data.copy() 
            
            user_id = data.get('user_id')          
            plan_name = data.get('plan_name')            
            user_type = data.get('user_type')       
            reward_amount = data.get('reward_amount')   
            trial_days = data.get('trial_days')

            try: 
                user_data = User.objects.filter(user_id=user_id).first()  # Use filter().first() to avoid exceptions
            except:
                user_data = None
            
            if user_data is None:
                return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)       
            
            try:
                current_sub = sub_user.objects.get(user_id=user_id, user_type=user_type, status=True).exclude(plan_name='Free')
            except:
                current_sub = None
            
            if current_sub:         
                return Response({'error': 'You have already subscribed plan.'}, status=status.HTTP_400_BAD_REQUEST)


            try:
                current_free_sub = sub_user.objects.get(user_id=user_id, user_type=user_type, status=True, plan_name='Free')
            except:
                current_free_sub = None
            
            if current_free_sub:      
                current_free_sub.status = False                
                current_free_sub.save()
                features = UserFeatures.objects.filter(user_id=user_id, user_type=current_free_sub.user_type)                
                features.delete()


            now = timezone.now()

            if plan_name not in ['Free', 'Lifetime']:
                no_of_mnts = int(plan_name.split()[0])
                expired_date = now + relativedelta(months=no_of_mnts) + timedelta(hours=5, minutes=30)            
                data['expired_date'] = expired_date
            elif plan_name == 'Free':
                if trial_days:
                    expired_date = now + relativedelta(days=trial_days) + timedelta(hours=5, minutes=30)
                    data['expired_date'] = expired_date
                else:
                    expired_date= None
            elif plan_name == 'Lifetime':
                expired_date= None

            data['sub_type'] = 'New'                             
            try:
                referred_user = User.objects.get(user_id=user_data.referred_by)            
                ref_sub_user = sub_user.objects.filter(user_id=referred_user.user_id, status=True)
            except:
                referred_user = None
                ref_sub_user = None            

            try:
                prev_plan = sub_user.objects.filter(user_id=user_id).exclude(plan_name='Free')
            except:
                prev_plan = None
            
            if plan_name != 'Free':
                if ref_sub_user and not prev_plan:                                      
                    for i in ref_sub_user:
                        if i.user_type == user_type: 
                            if user_type == "Buyer":
                                referred_user.no_of_referred_for_buyer = referred_user.no_of_referred_for_buyer + 1
                                referred_user.save()
                            elif user_type == "Tenant":
                                referred_user.no_of_referred_for_tenant = referred_user.no_of_referred_for_tenant + 1
                                referred_user.save()
                            elif user_type == "Individual Owner/Builder":
                                referred_user.no_of_referred_for_owner = referred_user.no_of_referred_for_owner + 1
                                referred_user.save()
                            elif user_type == "Landlord":
                                referred_user.no_of_referred_for_landlord = referred_user.no_of_referred_for_landlord + 1
                                referred_user.save()
                            elif user_type == "Agent":
                                referred_user.no_of_referred_for_agent = referred_user.no_of_referred_for_agent + 1
                                referred_user.save()   


            if reward_amount:
                user_data.total_points_earned = int(user_data.total_points_earned) + int(reward_amount)
                remaining_credits = int(user_data.credit_points)- int(reward_amount)
                if remaining_credits > 0:
                    user_data.credit_points = remaining_credits
                else:
                    user_data.credit_points = 0

            serializer = sub_userSerializer(data=data)
            if serializer.is_valid():
                serializer.save()

                update_user_features(user_id, data, user_type)

                return Response({'message': 'Sub User created', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    @extend_schema(request=sub_userSerializer)
    def put(self, request, pk):
        try:
            sub = sub_user.objects.get(pk=pk)
            serializer = sub_userSerializer(sub, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Sub User updated', 'data': serializer.data})
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except sub_user.DoesNotExist:
            return Response({'error': 'Sub User not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            sub = sub_user.objects.get(pk=pk)
            sub.delete()
            return Response({'message': 'Sub User deleted'})
        except sub_user.DoesNotExist:
            return Response({'error': 'Sub User not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)





@method_decorator(csrf_exempt, name='dispatch')
class AddOnUserAPI(APIView):    
    @extend_schema(request=UserAddOnSerializer)
    def post(self, request):
        try:     

            data = request.data.copy()             
            user_id = data.get('user_id')
            user_type = data.get('user_type')      

            try:
                current_sub = sub_user.objects.get(user_id=user_id, user_type=user_type, status=True)
            except:
                current_sub = None
            
            if current_sub is None:         
                return Response({'error': 'You have No subscribed plan.'}, status=status.HTTP_400_BAD_REQUEST)

            data['extend_to'] = current_sub.sub_id
      
            serializer = UserAddOnSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                
                update_user_features(user_id, data, user_type)

                return Response({'message': 'Add on plan created', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)





@method_decorator(csrf_exempt, name='dispatch')
class DeactivateSubUser(APIView):   
    @extend_schema(request=sub_userSerializer)
    def put(self, request, sub_id):
        sub = get_object_or_404(sub_user, pk=sub_id)

        # Force-set status to False
        serializer = sub_userSerializer(sub, data={'status': False}, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        
        return Response({'message': f'sub_user {sub_id} deactivated', 'data': serializer.data})





@method_decorator(csrf_exempt, name='dispatch')
class GetUserSubPlan(APIView):
    def get(self, request, user_id):
        try:
            user_plan = sub_user.objects.filter(user_id=user_id, status=True).order_by('-sub_id')
            serializer = sub_userSerializer(user_plan, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"status": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

@method_decorator(csrf_exempt, name='dispatch')
class GetUserAddon(APIView):
    def get(self, request, user_id):
        try:
            addOn_plan = UserAddOn.objects.filter(user_id=user_id)
            serializer = UserAddOnSerializer(addOn_plan, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"status": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

@method_decorator(csrf_exempt, name='dispatch')
class GetUserPlan(APIView):
    def get(self, request, user_id):
        try:                                    
            plan_feature = UserFeatures.objects.filter(user_id=user_id).order_by('-feature_id')
            serializer = UserFeaturesSerializer(plan_feature, many=True)            
            return Response(serializer.data, status=status.HTTP_200_OK)        
        except Exception as e:
            return Response({"status": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)



@method_decorator(csrf_exempt, name='dispatch')
class DeactivateFreePlansAPIView(APIView):
    @extend_schema(request=DeactivateFreePlansSerializer)
    def post(self, request):
        try:
            serializer = DeactivateFreePlansSerializer(data=request.data)
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            user_ids = serializer.validated_data['user_ids']
            if not user_ids:
                return Response({'error': 'user_ids must be a non-empty list'}, status=status.HTTP_400_BAD_REQUEST)

            deactivated_plans = []
            for user_id in user_ids:
                # Get all active free plans for this user
                free_plans = sub_user.objects.filter(user_id=user_id, plan_name='Free', status=True)
                if free_plans.exists():
                    user_types = list(free_plans.values_list('user_type', flat=True))
                    # Deactivate the plans
                    free_plans.update(status=False)
                    # Delete related UserFeatures
                    UserFeatures.objects.filter(user_id=user_id, user_type__in=user_types).delete()
                    deactivated_plans.append({'user_id': user_id, 'user_types': user_types})
                else:
                    deactivated_plans.append({'user_id': user_id, 'user_types': []})

            return Response({
                'message': 'Free plans deactivated and features removed for specified users',
                'data': deactivated_plans
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)





@method_decorator(csrf_exempt, name='dispatch')
class UpdateFreePlanTrialDaysAPIView(APIView):
    @extend_schema(request=UpdateFreePlanTrialDaysSerializer)
    def put(self, request):
        try:
            serializer = UpdateFreePlanTrialDaysSerializer(data=request.data)
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

            trial_days = serializer.validated_data.get('trial_days')
            plan_ids = serializer.validated_data['plan_ids']
            now = timezone.now()

            # Filter plans by IDs and ensure they are Free plans
            plans_to_update = subAdminplans.objects.filter(plan_id__in=plan_ids, plan_name='Free')
            if not plans_to_update.exists():
                return Response({'error': 'No valid Free plans found for the provided IDs'}, status=status.HTTP_400_BAD_REQUEST)

            updated_sub_user_ids = []
            reactivated_sub_user_ids = []

            if trial_days is not None:
                # Case 1: trial_days is provided - set new expiration date
                expired_date = now + relativedelta(days=trial_days) + timedelta(hours=5, minutes=30)
                updated_plan_count = plans_to_update.update(trial_days=trial_days)

                # For each updated plan, update corresponding sub_user records
                for plan in plans_to_update:
                    free_sub_users = sub_user.objects.filter(plan_name='Free', user_type=plan.user_type, status=True)
                    for subscription in free_sub_users:
                        subscription.expired_date = expired_date
                        subscription.save(update_fields=['expired_date', 'updated_at'])
                        updated_sub_user_ids.append(subscription.sub_id)

                return Response({
                    'message': 'Specified Free plans and their active free subscriptions updated',
                    'updated_free_plans': updated_plan_count,
                    'updated_sub_users': updated_sub_user_ids,
                    'new_expired_date': expired_date
                }, status=status.HTTP_200_OK)

            else:
                # Case 2: trial_days is None - clear trial_days and expired_date, reactivate if needed
                updated_plan_count = plans_to_update.update(trial_days=None)

                for plan in plans_to_update:
                    free_sub_users = sub_user.objects.filter(plan_name='Free', user_type=plan.user_type)
                    
                    for subscription in free_sub_users:
                        subscription.expired_date = None
                        subscription.save(update_fields=['expired_date', 'updated_at'])
                        updated_sub_user_ids.append(subscription.sub_id)

                        # If status is False, reactivate and create UserFeatures
                        if not subscription.status:
                            subscription.status = True
                            subscription.save(update_fields=['status'])
                            reactivated_sub_user_ids.append(subscription.sub_id)

                            # Create UserFeatures record
                            user_features_data = {
                                'user_id': subscription.user_id,
                                'user_type': subscription.user_type,
                                'buyer_no_unlimited': subscription.buyer_no_unlimited,
                                'buyer_no': subscription.buyer_no,
                                'no_of_properties_unlimited': subscription.no_of_properties_unlimited,
                                'no_of_liked_data_unlimited': subscription.no_of_liked_data_unlimited,
                                'matching_enquiry_unlimited': subscription.matching_enquiry_unlimited,
                                'no_of_properties': subscription.no_of_properties,
                                'no_of_liked_data': subscription.no_of_liked_data,
                                'matching_enquiry': subscription.matching_enquiry,
                            }
                            UserFeatures.objects.update_or_create(
                                user_id=subscription.user_id,
                                user_type=subscription.user_type,
                                defaults=user_features_data
                            )

                return Response({
                    'message': 'Specified Free plans cleared and subscriptions updated',
                    'updated_free_plans': updated_plan_count,
                    'cleared_subscriptions': updated_sub_user_ids,
                    'reactivated_subscriptions': reactivated_sub_user_ids,
                    'expired_date': None
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class CheckUserHasFreePlanView(APIView):
    def get(self, request, user_id):
        try:
            user = User.objects.get(user_id=user_id)
        except User.DoesNotExist:
            return Response({'has_free_plan': False, 'message': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        free_plans = subAdminplans.objects.filter(plan_name='Free', status=True)
        if not free_plans.exists():
            return Response({'has_free_plan': False, 'message': 'No Free plans are defined in subAdminplans'}, status=status.HTTP_200_OK)

        # If each Free plan (by user_type) exists in sub_user for this user, then true.
        missing_user_types = []
        for plan in free_plans:
            if not sub_user.objects.filter(user_id=user, user_type=plan.user_type, plan_name='Free', status=True).exists():
                missing_user_types.append(plan.user_type)

        has_free_plan = len(missing_user_types) == 0
        return Response(
            {
                'has_free_plan': has_free_plan,
                'missing_free_user_types': missing_user_types,
                'required_free_count': free_plans.count(),
            },
            status=status.HTTP_200_OK,
        )

    





@method_decorator(csrf_exempt, name='dispatch')
class UserReward(APIView):
    @extend_schema(request=sub_userSerializer)
    def post(self, request):
        try:
            
            data = request.data.copy()  
            user_id = data.get('user_id')    
            reward_type = data.get('reward_type')   
            sub_id = data.get('sub_id', None) 
            user_type = data.get('user_type')   
              

            user_data = get_object_or_404(User, pk=user_id)            


            if reward_type == 'Credits':
                    credit_points = data.get('credit_points')  
                    user_data.credit_points = int(user_data.credit_points) + int(credit_points)

                    if user_type == "Buyer":                        
                        user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_buyer
                        user_data.no_of_referred_for_buyer = 0
                        user_data.save()
                    elif user_type == "Tenant":                        
                        user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_tenant
                        user_data.no_of_referred_for_tenant = 0
                        user_data.save()
                    elif user_type == "Individual Owner/Builder":                    
                        user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_owner
                        user_data.no_of_referred_for_owner = 0
                        user_data.save()
                    elif user_type == "Landlord":                        
                        user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_landlord
                        user_data.no_of_referred_for_landlord = 0
                        user_data.save()
                    elif user_type == "Agent":                        
                        user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_agent
                        user_data.no_of_referred_for_agent = 0
                        user_data.save()                      

                    return Response({'message': 'You got credits points, use them to get plan.'}, status=status.HTTP_200_OK)                
            else:
                
                try:
                    previous_sub = sub_user.objects.get(user_id=user_id, sub_id=sub_id, user_type=user_type, status=True)
                except:
                    previous_sub = None
                
                if previous_sub is None:
                        return Response({'error': 'No active plan found for the user to upgrade.'}, status=status.HTTP_404_NOT_FOUND)   
                                                                
                try:
                    no_of_mnts = int(previous_sub.plan_name.split()[0])
                except (ValueError, AttributeError, IndexError):
                    return Response({'error': 'Invalid plan_name format for month extraction.'}, status=status.HTTP_400_BAD_REQUEST)
                
                new_expired_date = previous_sub.expired_date + relativedelta(months=no_of_mnts) if previous_sub.expired_date else None

                # Step 4: Create new subscription record
                new_sub = sub_user.objects.create(
                    user_id=previous_sub.user_id,
                    plan_name=previous_sub.plan_name,
                    user_type=previous_sub.user_type,
                    charges=previous_sub.charges,
                    reward_amount=0,
                    pay_amount=0,
                    buyer_no_unlimited =previous_sub.buyer_no_unlimited,
                    buyer_no=previous_sub.buyer_no,
                    no_of_properties_unlimited=previous_sub.no_of_properties_unlimited,
                    no_of_liked_data_unlimited=previous_sub.no_of_liked_data_unlimited,
                    matching_enquiry_unlimited=previous_sub.matching_enquiry_unlimited,
                    no_of_properties=previous_sub.no_of_properties,
                    no_of_liked_data=previous_sub.no_of_liked_data,
                    matching_enquiry=previous_sub.matching_enquiry,                    
                    expired_date=new_expired_date,
                    status=True,
                    upgraded_from=previous_sub.sub_id,
                    sub_type='Referral',
                )

                # Step 5: Update old subscription
                previous_sub.status = False
                previous_sub.upgraded_to = new_sub.sub_id
                previous_sub.save()

                user_data.upgrade_plan = user_data.upgrade_plan + 1

                if user_type == "Buyer":                        
                    user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_buyer
                    user_data.no_of_referred_for_buyer = 0
                    user_data.save()
                elif user_type == "Tenant":                        
                    user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_tenant
                    user_data.no_of_referred_for_tenant = 0
                    user_data.save()
                elif user_type == "Individual Owner/Builder":                    
                    user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_owner
                    user_data.no_of_referred_for_owner = 0
                    user_data.save()
                elif user_type == "Landlord":                        
                    user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_landlord
                    user_data.no_of_referred_for_landlord = 0
                    user_data.save()
                elif user_type == "Agent":                        
                    user_data.total_referred = user_data.total_referred + user_data.no_of_referred_for_agent
                    user_data.no_of_referred_for_agent = 0
                    user_data.save() 

                user_data.save()


                serializer = sub_userSerializer(new_sub)
                return Response({'message': 'Referral upgrade successful.', 'data': serializer.data}, status=status.HTTP_201_CREATED)
                                       
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)







@method_decorator(csrf_exempt, name='dispatch')
class SendOTPAPIView(APIView):

    @extend_schema(request=sendotpserializer)
    def post(self, request):

        try:
            mobile_no = request.data.get('mobile_no')

            if not mobile_no:
                return Response({
                    "status": False,
                    "message": "Mobile number is required."
                }, status=status.HTTP_400_BAD_REQUEST)

            # Check whether user exists
            try:
                user = User.objects.get(mobile_no=mobile_no)

            except User.DoesNotExist:
                return Response({
                    "status": False,
                    "message": "User with this mobile number does not exist."
                }, status=status.HTTP_404_NOT_FOUND)

            # Generate OTP
            otp = str(random.randint(1000, 9999))

            # Send OTP through SMSJUST
            sms_response = send_sms_otp(mobile_no, otp)

            # Save OTP only after SMS request succeeds
            UserOTP.objects.create(
                mobile_no=mobile_no,
                otp=otp
            )

            return Response({
                "status": True,
                "message": "OTP sent successfully to your mobile number."
            }, status=status.HTTP_200_OK)

        except requests.exceptions.Timeout:
            logger.exception("SMSJUST request timed out")

            return Response({
                "status": False,
                "message": "SMS service timed out. Please try again."
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except requests.exceptions.RequestException:
            logger.exception("SMSJUST API request failed")

            return Response({
                "status": False,
                "message": "Unable to send OTP. Please try again later."
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except ImproperlyConfigured:
            logger.exception("SMS configuration error")

            return Response({
                "status": False,
                "message": "SMS service configuration is incomplete."
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except Exception:
            logger.exception("Unexpected error in SendOTPAPIView")

            return Response({
                "status": False,
                "message": "An unexpected error occurred."
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class VerifyOTPAPIView(APIView):

    @extend_schema(request=verifyotpserializer)
    def post(self, request):

        try:
            mobile_no = request.data.get('mobile_no')
            otp = request.data.get('otp')

            if not mobile_no or not otp:
                return Response({
                    "status": False,
                    "message": "Mobile number and OTP are required."
                }, status=status.HTTP_400_BAD_REQUEST)

            # Get latest OTP for mobile number
            otp_rec = UserOTP.objects.filter(
                mobile_no=mobile_no
            ).order_by('-pk').first()

            if otp_rec and otp_rec.otp == str(otp):

                return Response({
                    "status": True,
                    "message": "OTP verified. You can now reset your password."
                }, status=status.HTTP_200_OK)

            else:
                return Response({
                    "status": False,
                    "message": "Invalid OTP or mobile number."
                }, status=status.HTTP_400_BAD_REQUEST)

        except Exception:
            logger.exception("Unexpected error in VerifyOTPAPIView")

            return Response({
                "status": False,
                "message": "An unexpected error occurred."
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class ResetPasswordAPIView(APIView):

    @extend_schema(request=resetpasswordserializer)
    def post(self, request):

        try:
            mobile_no = request.data.get('mobile_no')
            otp = request.data.get('otp')
            password = request.data.get('password')

            if not mobile_no or not otp or not password:
                return Response({
                    "status": False,
                    "message": "Mobile number, OTP, and new password are required."
                }, status=status.HTTP_400_BAD_REQUEST)

            # Get latest OTP record
            otp_record = UserOTP.objects.filter(
                mobile_no=mobile_no
            ).order_by('-pk').first()

            # Verify OTP
            if not otp_record or otp_record.otp != str(otp):
                return Response({
                    "status": False,
                    "message": "Invalid OTP."
                }, status=status.HTTP_400_BAD_REQUEST)

            # Get user using mobile number
            try:
                user = User.objects.get(mobile_no=mobile_no)

            except User.DoesNotExist:
                return Response({
                    "status": False,
                    "message": "User not found."
                }, status=status.HTTP_404_NOT_FOUND)

            # Update password
            user.password = make_password(password)
            user.save()

            # Delete OTP after successful password reset
            otp_record.delete()

            return Response({
                "status": True,
                "message": "Password reset successful."
            }, status=status.HTTP_200_OK)

        except Exception:
            logger.exception("Unexpected error in ResetPasswordAPIView")

            return Response({
                "status": False,
                "message": "An unexpected error occurred."
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class RazorpayWebhookView(APIView):
    """
    Handle Razorpay webhook events
    """
    def verify_webhook_signature(self, request):
        webhook_secret = settings.RAZORPAY_WEBHOOK_SECRET
        received_signature = request.headers.get('X-Razorpay-Signature', '')
        
        # Get the raw request body as bytes
        request_body = request.body
        
        # Verify the signature
        import hmac
        import hashlib
        
        key = bytes(webhook_secret, 'utf-8')
        signature = hmac.new(key, request_body, hashlib.sha256).hexdigest()
        
        return hmac.compare_digest(signature, received_signature)

    
    

    @extend_schema(request=TransactionSerializer)
    def post(self, request):
        try:
            # Verify webhook signature
            if not self.verify_webhook_signature(request):
                return Response({'error': 'Invalid signature'}, status=status.HTTP_401_UNAUTHORIZED)
            
            event = request.data
            event_type = event.get('event')
            
            # Extract relevant data from the webhook payload
            payment_entity = event.get('payload', {}).get('payment', {}).get('entity', {})
            subscription_entity = event.get('payload', {}).get('subscription', {}).get('entity', {})
            
            # Common fields
            payment_id = payment_entity.get('id')
            order_id = payment_entity.get('order_id')
            amount = payment_entity.get('amount')
            if amount:
                amount = float(amount) / 100  # Convert to currency unit
            
            # Get subscription details if available
            subscription_id = subscription_entity.get('id') or payment_entity.get('subscription_id')
            plan_id = subscription_entity.get('plan_id')
            
            # Get customer details
            customer_id = payment_entity.get('customer_id') or subscription_entity.get('customer_id')
            
            # Get user instance by razor_user_id
            try:
                user = User.objects.get(razor_user_id=customer_id)                
            except User.DoesNotExist:
                # Handle case where user is not found
                print(f"User with razor_user_id {customer_id} not found")             

            # Create or update transaction
            transaction_data = {
                'user_id': user,  # Assuming customer_id maps to user_id in your system
                'customer_id': customer_id,
                'plan_name': '',  # Will be updated if plan details are available
                'order_id': order_id,
                'payment_id': payment_id,
                'plan_id': plan_id,
                'subscription_id': subscription_id,
                'amount': amount,
                'transaction_status': payment_entity.get('status', '').upper(),
                'invoice_id': payment_entity.get('invoice_id')
            }
            
            # If this is a subscription-related event, try to get plan details
            if subscription_id or plan_id:
                try:
                    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
                    
                    # Get plan details
                    if plan_id:
                        plan = client.plan.fetch(plan_id)
                        transaction_data['plan_name'] = plan.get('item', {}).get('name', '')
                    
                    # If we have subscription_id but not plan_id, get it from subscription
                    elif subscription_id and not plan_id:
                        subscription = client.subscription.fetch(subscription_id)
                        plan_id = subscription.get('plan_id')
                        if plan_id:
                            plan = client.plan.fetch(plan_id)
                            transaction_data['plan_name'] = plan.get('item', {}).get('name', '')
                            transaction_data['plan_id'] = plan_id
                except Exception as e:
                    print(f"Error fetching plan/subscription details: {str(e)}")
            
            # Create or update the transaction
            if payment_id:
                transaction, created = Transaction.objects.update_or_create(
                    payment_id=payment_id,
                    defaults=transaction_data
                )
            
            # Handle specific event types
            if event_type == 'payment.captured':                                
                transaction.transaction_status = 'PAYMENT CAPTURED'
                transaction.save()

            elif event_type == 'payment.authorized':
                transaction.transaction_status = 'PAYMENT AUTHORIZED'
                transaction.save()
                
            elif event_type == 'payment.failed':
                transaction.transaction_status = 'PAYMENT FAILED'
                transaction.save()
                
            elif event_type == 'subscription.activated':
                transaction.transaction_status = 'SUBSCRIPTION ACTIVATED'
                transaction.save()
                
            elif event_type == 'subscription.charged':
                transaction.transaction_status = 'SUBSCRIPTION CHARGED'
                transaction.save()
                
            elif event_type == 'subscription.halted':                
                transaction.transaction_status = 'SUBSCRIPTION HALTED'
                transaction.save()
                
            elif event_type == 'subscription.cancelled':
                transaction.transaction_status = 'SUBSCRIPTION CANCELLED'
                transaction.save()
                
            elif event_type == 'subscription.completed':
                transaction.transaction_status = 'SUBSCRIPTION COMPLETED'
                transaction.save()

            return Response({'status': 'success'}, status=status.HTTP_200_OK)
            
        except Exception as e:
            print(f"Error processing webhook: {str(e)}")
            return Response(
                {'error': 'Error processing webhook', 'details': str(e)}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    



@method_decorator(csrf_exempt, name='dispatch')
class ConversationAPIView(APIView):

    @extend_schema(request=markAsReadChartSerializer)
    def post(self, request):

        user_id = request.data.get("user_id")
        receiver_id = request.data.get("receiver_id")
        property_id = request.data.get("property_id")

        if not user_id or not receiver_id or not property_id:
            return Response(
                {"error": "user_id, receiver_id, and property_id required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Update unread messages
        ChatMessage.objects.filter(
            user_id=user_id,
            receiver=receiver_id,
            property_id=property_id,
            is_read=False
        ).update(is_read=True)

        return Response({
            "status": True            
        })




@method_decorator(csrf_exempt, name='dispatch')
class iosUsersView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                obj = iosUsers.objects.get(pk=pk)
                serializer = iosUsersSerializer(obj)
                return Response(serializer.data)
            else:
                objs = iosUsers.objects.all().order_by('-user_id')
                serializer = iosUsersSerializer(objs, many=True)
                return Response(serializer.data)
        except iosUsers.DoesNotExist:
            return Response({'error': 'iosUsers not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @extend_schema(request=iosUsersSerializer)
    def post(self, request):
        try:
            serializer = iosUsersSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'iosUsers created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @extend_schema(request=iosUsersSerializer)
    def put(self, request, pk):
        try:
            obj = iosUsers.objects.get(pk=pk)
            serializer = iosUsersSerializer(obj, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'iosUsers updated successfully', 'data': serializer.data})
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except iosUsers.DoesNotExist:
            return Response({'error': 'iosUsers not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            obj = iosUsers.objects.get(pk=pk)
            obj.delete()
            return Response({'message': 'iosUsers deleted successfully'})
        except iosUsers.DoesNotExist:
            return Response({'error': 'iosUsers not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


            
