from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.contrib.auth.hashers import make_password
from django.contrib.auth.hashers import check_password
from django.shortcuts import get_object_or_404
from django.db import models
from django.db.models import Case, IntegerField, Q, When
from .models import *
from .serializers import *
import os
import re
from datetime import datetime, timedelta
from django.utils import timezone
import json
import threading



import math
import hashlib

from django.db.models import (
    Q,
    F,
    Value,
    FloatField,
    Case,
    When,
)
from django.db.models.functions import (
    Cast,
    Trim,
    Radians,
    Sin,
    Cos,
    Sqrt,
    Power,
    ASin,
    Round,
    Least,
    Greatest,
)
from rest_framework import serializers

from django.db import transaction
from rest_framework.parsers import (
    MultiPartParser,
    FormParser,
    JSONParser,
)

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.utils import extend_schema
from cache_config import (
    cache_manager, 
    get_total_property_requests_count, 
    get_looking_for_count, 
    update_total_property_requests_count, 
    update_looking_for_count,
    get_total_bank_auction_properties_count,
    update_total_bank_auction_properties_count,
    get_total_properties_count_fast,
    update_total_properties_count,
    get_property_type_count_fast,
    get_total_ad_properties_count_fast,
    get_type_count_fast,
    get_property_filter_count_fast,
    bump_cache_version,
    versioned_cache_key,
)
from meilisearch_helpers import (
    get_meilisearch_bank_index, 
    MEILI_BANK_DISPLAYED, 
    MEILI_BANK_SEARCHABLE,
    get_meilisearch_property_index,
    get_meilisearch_ad_property_index,
    MEILI_AD_PROPERTY_DISPLAYED,
    MEILI_PROPERTY_DISPLAYED,
    MEILI_PROPERTY_SEARCHABLE,
    get_meilisearch_wanted_index,
    MEILI_WANTED_DISPLAYED,
    MEILI_WANTED_SEARCHABLE
)

def build_property_cache_key(search_query, property_type_filter, type_filter, category_name_filter, page, page_size, chunk, chunk_number):
    safe_search = re.sub(r'[^A-Za-z0-9_]+', '_', (search_query or '').strip().lower()) if search_query else 'all'
    safe_prop_type = re.sub(r'[^A-Za-z0-9_]+', '_', (property_type_filter or '').strip().lower()) if property_type_filter else 'all'
    safe_type = re.sub(r'[^A-Za-z0-9_]+', '_', (type_filter or '').strip().lower()) if type_filter else 'all'
    safe_category = re.sub(r'[^A-Za-z0-9_]+', '_', (category_name_filter or '').strip().lower()) if category_name_filter else 'all'
    return f"property_search_{safe_search}_{safe_prop_type}_{safe_type}_{safe_category}_{page}_{page_size}_{chunk}_{chunk_number}"

def perform_meilisearch_properties(search_query, property_type_filter, type_filter, category_name_filter, actual_offset, actual_page_size, price_min=None, price_max=None, exclude_role=None, posted_by=None, exclude_posted_by=None, admin_status=None):
    index = get_meilisearch_property_index()
    if not index:
        return None, None

    filter_clauses = []
    
    if exclude_role:
        filter_clauses.append(f'user_role != "{exclude_role}"')
    
    if property_type_filter:
        filter_clauses.append(f'property_type = "{property_type_filter}"')
    if category_name_filter:
        filter_clauses.append(f'category_name = "{category_name_filter}"')
    if type_filter:
        filter_clauses.append(f'type = "{type_filter}"')
    if posted_by:
        filter_clauses.append(f'posted_by = "{posted_by}"')
    if exclude_posted_by:
        filter_clauses.append(f'posted_by != "{exclude_posted_by}"')
    if admin_status and admin_status != 'All':
        filter_clauses.append(f'Admin_status = "{admin_status}"')
    
    # Add price range filters
    if price_min is not None:
        filter_clauses.append(f'price >= {price_min}')
    if price_max is not None:
        filter_clauses.append(f'price <= {price_max}')

    options = {
        'filter': filter_clauses if filter_clauses else None,
        'attributesToRetrieve': MEILI_PROPERTY_DISPLAYED,
        'offset': actual_offset,
        'limit': actual_page_size,
        'matchingStrategy': 'all' if len(re.findall(r'\w+', search_query)) > 1 else 'last',
    }

    try:
        search_result = index.search(search_query, options)
        hits = search_result.get('hits', [])
        # Ensure results are ordered by property_id descending when present
        try:
            hits = sorted(hits, key=lambda x: int(x.get('property_id') or x.get('property_id', 0)), reverse=True)
        except Exception:
            pass
        total_count = search_result.get('estimatedTotalHits') or search_result.get('nbHits') or len(hits)
        return hits[:actual_page_size], total_count
    except Exception:
        return None, None

def perform_db_search_properties(search_query, property_type_filter, type_filter, category_name_filter, actual_offset, actual_page_size, price_min=None, price_max=None, exclude_role=None, posted_by=None, exclude_posted_by=None, admin_status=None):
    # BASE FILTERS: Approved status is MANDATORY
    queryset = Property.objects.all().order_by('-property_id')
    
    if exclude_role:
        queryset = queryset.exclude(user_id__role=exclude_role)
        
    queryset = queryset.select_related('user_id', 'category_id').only(
        'property_id', 'property_name', 'location', 'posted_by', 'property_type', 
        'type', 'facing', 'site_area', 'price', 'units', 'mobile_no',
        'user_id__first_name', 'user_id__last_name', 'user_id__mobile_no', 'user_id__email',
        'category_id__category', 'Admin_status'
    )
    
    if property_type_filter:
        queryset = queryset.filter(property_type__iexact=property_type_filter)
    if category_name_filter:
        queryset = queryset.filter(category_id__category__iexact=category_name_filter)
    if type_filter:
        queryset = queryset.filter(type__iexact=type_filter)
    if posted_by:
        queryset = queryset.filter(posted_by__iexact=posted_by)
    if exclude_posted_by:
        queryset = queryset.exclude(posted_by__iexact=exclude_posted_by)
    if admin_status and admin_status != 'All':
        queryset = queryset.filter(Admin_status__iexact=admin_status)
    

    # Add price range filters to DB search
    if price_min is not None:
        queryset = queryset.filter(price__gte=price_min)
    if price_max is not None:
        queryset = queryset.filter(price__lte=price_max)
    
    if search_query:
        search_query_lower = search_query.lower().strip()
        
        # Optimization: If query is exactly a known categorical value, use exact matching
        if search_query_lower in ['builder', 'agent', 'individual owner', 'individual owner/builder']:
            search_q = Q(posted_by__iexact=search_query_lower)
        elif search_query_lower in ['sell', 'rent', 'lease']:
            search_q = Q(type__iexact=search_query_lower)
        else:
            search_q = (
                Q(property_name__icontains=search_query) |
                Q(location__icontains=search_query) |
                Q(posted_by__icontains=search_query) |
                Q(property_type__icontains=search_query) |
                Q(type__icontains=search_query) |
                Q(category_id__category__icontains=search_query) |
                Q(user_id__first_name__icontains=search_query) |
                Q(user_id__last_name__icontains=search_query) |
                Q(facing__icontains=search_query) |
                Q(Admin_status__icontains=search_query)                
            )
        
        # Numeric searches for BHK, Bedrooms, etc.
        digit_match = re.search(r'(\d+)', search_query)
        if digit_match:
            val = int(digit_match.group(1))
            if 'bhk' in search_query.lower():
                search_q |= Q(_1bhk_count=val) | Q(_2bhk_count=val) | Q(_3bhk_count=val) | Q(_4bhk_count=val)
            if 'bedroom' in search_query.lower():
                search_q |= Q(bedrooms_count=val)
            if 'flore' in search_query.lower() or 'floor' in search_query.lower():
                search_q |= Q(no_of_flores=val)
        
        queryset = queryset.filter(search_q)

    # Get total count for pagination with caching
    if search_query or price_min or price_max or exclude_role or category_name_filter or posted_by or exclude_posted_by:
        # Cache the count for search results as it takes 30s+ for 800k records
        cache_key = versioned_cache_key(
            f"search_count_{re.sub(r'[^A-Za-z0-9]+', '_', (search_query or '').lower())}_{property_type_filter}_{type_filter}_{category_name_filter}_{price_min}_{price_max}_{exclude_role}_{posted_by}_{exclude_posted_by}",
            "properties",
        )
        total_count = cache_manager.get(cache_key)
        
        if total_count is None:
            total_count = queryset.count()
            cache_manager.set(cache_key, total_count, 3600)
        else:
            total_count = int(total_count)
    else:
        # For non-search/non-price queries, use the fast global count (which already has base filters applied in logic)
        total_count = get_total_properties_count_fast()

    objs = queryset.prefetch_related('property_images')[actual_offset:actual_offset + actual_page_size]
    
    data = []
    for obj in objs:
        data.append({
            'property_id': obj.property_id,
            'property_name': obj.property_name,
            'property_type': obj.property_type,
            'posted_by': obj.posted_by,
            'facing': obj.facing,
            'site_area': obj.site_area,
            'price': obj.price,
            'location': obj.location,
            'Admin_status': obj.Admin_status,
            'user_id': obj.user_id.user_id if obj.user_id else None,
            'user_first_name': obj.user_id.first_name if obj.user_id else '',
            'user_last_name': obj.user_id.last_name if obj.user_id else '',
            'user_mobile_no': obj.user_id.mobile_no if obj.user_id else '',
            'category_id': obj.category_id.category_id if obj.category_id else None,
            'category_name': obj.category_id.category if obj.category_id else '',
            'property_images': [{'id': img.id, 'image': img.image.name} for img in obj.property_images.all()],
            'user_email': obj.user_id.email if obj.user_id else '',
            'type': obj.type,
            'min_budget': obj.min_budget,
            'max_budget': obj.max_budget,
            'min_acres': obj.min_acres,
            'max_acres': obj.max_acres
        })
    
    return data, total_count

def build_wanted_property_cache_key(search_query, looking_for_filter, property_type_filter, page, page_size, chunk, chunk_number, user_id=None):
    safe_search = re.sub(r'[^A-Za-z0-9_]+', '_', (search_query or '').strip().lower()) if search_query else 'all'
    safe_looking = re.sub(r'[^A-Za-z0-9_]+', '_', (looking_for_filter or '').strip().lower()) if looking_for_filter else 'all'
    safe_prop_type = re.sub(r'[^A-Za-z0-9_]+', '_', (property_type_filter or '').strip().lower()) if property_type_filter else 'all'
    safe_user = user_id if user_id else 'all'
    return f"wanted_search_v2_{safe_search}_{safe_looking}_{safe_prop_type}_{safe_user}_{page}_{page_size}_{chunk}_{chunk_number}"

def perform_meilisearch_property_requests(search_query, looking_for_filter, property_type_filter, actual_offset, actual_page_size, user_id=None):
    index = get_meilisearch_wanted_index()
    if not index:
        return None, None

    filter_clauses = []
    if looking_for_filter:
        filter_clauses.append(f'looking_for = "{looking_for_filter}"')
    if property_type_filter:
        filter_clauses.append(f'property_type = "{property_type_filter}"')
    if user_id:
        filter_clauses.append(f'user_id = {user_id}')

    options = {
        'filter': filter_clauses if filter_clauses else None,
        'attributesToRetrieve': MEILI_WANTED_DISPLAYED,
        'offset': actual_offset,
        'limit': actual_page_size,
        'matchingStrategy': 'all' if len(re.findall(r'\w+', search_query)) > 1 else 'last',
    }

    try:
        search_result = index.search(search_query, options)
        hits = search_result.get('hits', [])
        # Ensure results are ordered by req_id descending when present
        try:
            hits = sorted(hits, key=lambda x: int(x.get('req_id') or x.get('req_id', 0)), reverse=True)
        except Exception:
            pass
        total_count = search_result.get('estimatedTotalHits') or search_result.get('nbHits') or len(hits)
        return hits[:actual_page_size], total_count
    except Exception:
        return None, None

def perform_db_search_property_requests(search_query, looking_for_filter, property_type_filter, actual_offset, actual_page_size, user_id=None):
    # Order by newest requests first
    queryset = PropertyRequest.objects.all().order_by('-req_id').select_related('user_id').prefetch_related('pro_loc').only(
        'req_id', 'user_id', 'looking_for', 'property_type', 'min_budget', 'max_budget',
        'no_of_bedrooms', 'area', 'units', 'created_at', 'updated_at',
        'user_id__first_name', 'user_id__last_name', 'user_id__mobile_no', 'user_id__email'
    )

    if user_id:
        queryset = queryset.filter(user_id=user_id)
    if looking_for_filter:
        queryset = queryset.filter(looking_for__iexact=looking_for_filter)
    if property_type_filter:
        queryset = queryset.filter(property_type__iexact=property_type_filter)

    if search_query:
        search_query_lower = search_query.lower().strip()

        # Optimization: If query is exactly a known categorical value, use exact matching
        if search_query_lower in ['purchase', 'rent', 'lease', 'jv/jd', 'build to suit']:
            search_q = Q(looking_for__iexact=search_query_lower)
        else:
            search_q = (
                Q(user_id__first_name__icontains=search_query) |
                Q(user_id__last_name__icontains=search_query) |
                Q(looking_for__icontains=search_query) |
                Q(property_type__icontains=search_query) |
                Q(pro_loc__location__icontains=search_query) |
                Q(comment__icontains=search_query)
            )

        # Numeric searches for BHK/Bedrooms
        digit_match = re.search(r'(\d+)', search_query)
        if digit_match:
            val = int(digit_match.group(1))
            if 'bedroom' in search_query.lower():
                search_q |= Q(no_of_bedrooms=val)

        queryset = queryset.filter(search_q).distinct()

    # Cache the count for search results as it's slow for large datasets
    if search_query or user_id:
        cache_key = versioned_cache_key(
            f"wanted_search_count_{re.sub(r'[^A-Za-z0-9]+', '_', search_query.lower())}_{looking_for_filter}_{property_type_filter}_{user_id}",
            "property_requests",
        )
        total_count = cache_manager.get(cache_key)

        if total_count is None:
            total_count = queryset.count()
            cache_manager.set(cache_key, total_count, 3600)
        else:
            total_count = int(total_count)
    else:
        total_count = get_total_property_requests_count()

    objs = queryset[actual_offset:actual_offset + actual_page_size]

    data = []
    for obj in objs:
        # collect all location strings
        locs = [l.location for l in obj.pro_loc.all() if l.location]
        # If a search_query is provided, prefer the locations that match the query
        if search_query and locs:
            matches = [l for l in locs if search_query.lower() in l.lower()]
            if matches:
                location_val = '\n'.join(matches)
            else:
                # no matching location strings; fall back to first location
                location_val = locs[0]
        else:
            # default: join all locations into a comma separated string (preserves previous behavior for locations_str)
            location_val = ', '.join(locs) if locs else '-'

        data.append({
            'req_id': obj.req_id,
            'user_id': obj.user_id_id,
            'user_first_name': obj.user_id.first_name if obj.user_id else '',
            'user_last_name': obj.user_id.last_name if obj.user_id else '',
            'user_mobile_no': obj.user_id.mobile_no if obj.user_id else '',
            'user_email': obj.user_id.email if obj.user_id else '',
            'looking_for': obj.looking_for,
            'property_type': obj.property_type,
            'min_budget': obj.min_budget,
            'max_budget': obj.max_budget,
            'no_of_bedrooms': obj.no_of_bedrooms,
            'location': location_val,
            'area': obj.area,
            'units': obj.units,
            'created_at': obj.created_at,
            'updated_at': obj.updated_at,
        })

    return data, total_count

def build_bank_search_cache_key(search_query, property_type_filter, page, page_size, chunk, chunk_number):
    safe_search = re.sub(r'[^A-Za-z0-9_]+', '_', (search_query or '').strip().lower()) if search_query else 'all'
    safe_type = re.sub(r'[^A-Za-z0-9_]+', '_', (property_type_filter or '').strip().lower()) if property_type_filter else 'all'
    return f"bank_search_{safe_search}_{safe_type}_{page}_{page_size}_{chunk}_{chunk_number}"

def perform_meilisearch_bank_properties(search_query, property_type_filter, actual_offset, actual_page_size):
    index = get_meilisearch_bank_index()
    if not index:
        return None, None

    filter_clauses = []
    if property_type_filter:
        filter_clauses.append(f'property_type = "{property_type_filter}"')

    options = {
        'filter': filter_clauses if filter_clauses else None,
        'attributesToRetrieve': MEILI_BANK_DISPLAYED,
        'offset': actual_offset,
        'limit': actual_page_size,
        'matchingStrategy': 'all' if len(re.findall(r'\w+', search_query)) > 1 else 'last',
    }

    try:
        search_result = index.search(search_query, options)
        hits = search_result.get('hits', [])
        # Ensure results are ordered by bankprop_id descending when present
        try:
            hits = sorted(hits, key=lambda x: int(x.get('bankprop_id') or x.get('bankprop_id', 0)), reverse=True)
        except Exception:
            pass
        # Simple ratio match check if needed
        total_count = search_result.get('estimatedTotalHits') or search_result.get('nbHits') or len(hits)
        return hits[:actual_page_size], total_count
    except Exception:
        return None, None

def perform_db_search_bank_properties(search_query, property_type_filter, actual_offset, actual_page_size):
    queryset = BankAuctionProperty.objects.all().order_by('-bankprop_id')
    if property_type_filter:
        queryset = queryset.filter(property_type__icontains=property_type_filter)
    
    if search_query:
        search_query_lower = search_query.lower().strip()
        
        # Optimization: Use exact matching for property type if it matches exactly
        if search_query_lower in ['plot', 'land', 'villa', 'flat', 'apartment', 'house']:
            search_q = Q(property_type__iexact=search_query_lower)
        else:
            search_q = (
                Q(bank_name__icontains=search_query) |
                Q(property_type__icontains=search_query) |
                Q(action_type__icontains=search_query) |
                Q(location__icontains=search_query) |
                Q(city_town__icontains=search_query) |
                Q(area_town__icontains=search_query) |
                Q(description__icontains=search_query)
            )
        queryset = queryset.filter(search_q)

    # Cache the count for search results
    if search_query:
        cache_key = versioned_cache_key(
            f"bank_search_count_{re.sub(r'[^A-Za-z0-9]+', '_', search_query.lower())}_{property_type_filter}",
            "bank_auction_properties",
        )
        total_count = cache_manager.get(cache_key)
        if total_count is None:
            total_count = queryset.count()
            cache_manager.set(cache_key, total_count, 3600)
        else:
            total_count = int(total_count)
    else:
        total_count = get_total_bank_auction_properties_count()

    # BankAuctionProperty has related documents via 'bank_pro_doc'
    objs = queryset.select_related('user_id').prefetch_related('bank_pro_doc')[actual_offset:actual_offset + actual_page_size]
    
    data = []
    for obj in objs:
        data.append({
            'bankprop_id': obj.bankprop_id,
            'bank_name': obj.bank_name,
            'property_type': obj.property_type,
            'action_type': obj.action_type,
            'price': obj.reserve_price,
            'reserve_price': obj.reserve_price,
            'emd_amount': obj.emd_amount,
            'possession_status': obj.possession_status,            
            'location': obj.location,
            'city_town': obj.city_town,
            'area_town': obj.area_town,
            'description': obj.description,
            # Return related bank documents under 'bank_pro_doc' key
            'bank_pro_doc': [{'doc_id': doc.doc_id, 'document': doc.document.name} for doc in obj.bank_pro_doc.all()],
            'user_first_name': obj.user_id.first_name if obj.user_id else '',
            'user_last_name': obj.user_id.last_name if obj.user_id else '',
            'user_mobile_no': obj.user_id.mobile_no if obj.user_id else '',
            'user_email': obj.user_id.email if obj.user_id else ''
        })
    return data, total_count

# --- Global Variable for total count (for faster access) ---
total_properties_count = 0
total_bank_properties_count = 0

def get_total_properties_count():
    global total_properties_count
    if total_properties_count == 0:
        total_properties_count = Property.objects.count()
    return total_properties_count

def get_total_bank_properties_count():
    global total_bank_properties_count
    if total_bank_properties_count == 0:
        total_bank_properties_count = BankAuctionProperty.objects.count()
    return total_bank_properties_count


def get_total_ad_properties_count():
    return get_total_ad_properties_count_fast()



def build_ad_property_cache_key_old(search_query, property_type, type_filter,
                                location, displaying_pannels, admin_status,
                                status_filter, page, page_size, chunk,
                                chunk_number):
    payload = {
        'search': (search_query or '').strip().lower(),
        'property_type': (property_type or '').strip().lower(),
        'type': (type_filter or '').strip().lower(),
        'location': (location or '').strip().lower(),
        'displaying_pannels': (displaying_pannels or '').strip().lower(),
        'Admin_status': (admin_status or '').strip().lower(),
        'status': (status_filter or '').strip().lower(),
        'page': page,
        'page_size': page_size,
        'chunk': chunk,
        'chunk_number': chunk_number,
    }
    return f"ad_property_search_{json.dumps(payload, sort_keys=True)}"


def build_ad_property_cache_key(
    search_query,
    property_type,
    type_filter,
    location,
    displaying_pannels,
    priority,
    admin_status,
    status_filter,
    user_id,
    page,
    page_size,
    chunk,
    chunk_number,
):
    payload = {
        "search": (search_query or "").strip().lower(),
        "property_type": (property_type or "").strip().lower(),
        "type": (type_filter or "").strip().lower(),
        "location": (location or "").strip().lower(),
        "displaying_pannels": (displaying_pannels or "").strip().lower(),
        "priority": (priority or "").strip().lower(),
        "Admin_status": (admin_status or "").strip().lower(),
        "status": (status_filter or "").strip().lower(),

        # IMPORTANT
        "user_id": str(user_id or "").strip(),

        "page": page,
        "page_size": page_size,
        "chunk": chunk,
        "chunk_number": chunk_number,
    }

    return f"ad_property_search_{json.dumps(payload, sort_keys=True)}"


def _meili_filter_value(value):
    return str(value).replace('\\', '\\\\').replace('"', '\\"')


def perform_meilisearch_ad_properties_old(search_query, property_type, type_filter,
                                      location, displaying_pannels,
                                      admin_status, status_filter,
                                      actual_offset, actual_page_size):
    index = get_meilisearch_ad_property_index()
    if not index:
        return None, None

    clauses = []
    for field, value in (
        ('property_type', property_type),
        ('type', type_filter),
        ('location', location),
        ('Admin_status', admin_status if admin_status != 'All' else ''),
    ):
        if value:
            clauses.append(f'{field} = "{_meili_filter_value(value)}"')
    if displaying_pannels:
        clauses.append(
            f'displaying_pannels = "{_meili_filter_value(displaying_pannels)}"'
        )
    if status_filter != '':
        clauses.append(f'status = {status_filter.lower() == "true"}')

    try:
        result = index.search(search_query or '', {
            'filter': clauses or None,
            'attributesToRetrieve': MEILI_AD_PROPERTY_DISPLAYED,
            'offset': actual_offset,
            'limit': actual_page_size,
            'matchingStrategy': 'all' if len(re.findall(r'\w+', search_query)) > 1 else 'last',
        })
        hits = result.get('hits', [])
        hits.sort(key=lambda item: int(item.get('property_id', 0)), reverse=True)
        total_count = result.get('estimatedTotalHits') or result.get('nbHits') or len(hits)
        return hits[:actual_page_size], total_count
    except Exception:
        return None, None



def perform_meilisearch_ad_properties(
    search_query,
    property_type,
    type_filter,
    location,
    displaying_pannels,
    priority,
    admin_status,
    status_filter,
    actual_offset,
    actual_page_size,
    user_id=None,
):
    """
    Search AdProperty records from Meilisearch.

    Supports filtering by:

    - user_id
    - property_type
    - type
    - location
    - displaying_pannels
    - priority
    - Admin_status
    - status
    """

    # ============================================================
    # GET MEILISEARCH INDEX
    # ============================================================

    index = get_meilisearch_ad_property_index()

    if not index:
        return None, None

    # ============================================================
    # FILTER CLAUSES
    # ============================================================

    clauses = []

    # ============================================================
    # PROPERTY TYPE
    # ============================================================

    if property_type:

        clauses.append(
            f'property_type = '
            f'"{_meili_filter_value(property_type)}"'
        )

    # ============================================================
    # TYPE
    # ============================================================

    if type_filter:

        clauses.append(
            f'type = '
            f'"{_meili_filter_value(type_filter)}"'
        )

    # ============================================================
    # LOCATION
    # ============================================================

    if location:

        clauses.append(
            f'location = '
            f'"{_meili_filter_value(location)}"'
        )

    # ============================================================
    # ADMIN STATUS
    # ============================================================

    if (
        admin_status
        and admin_status != "All"
    ):

        clauses.append(
            f'Admin_status = '
            f'"{_meili_filter_value(admin_status)}"'
        )

    # ============================================================
    # DISPLAYING PANELS
    # ============================================================

    if displaying_pannels:

        clauses.append(
            f'displaying_pannels = '
            f'"{_meili_filter_value(displaying_pannels)}"'
        )

    if priority:

        clauses.append(
            f'priority = '
            f'"{_meili_filter_value(priority)}"'
        )

    # ============================================================
    # STATUS
    # ============================================================

    if status_filter != "":

        status_value = (
            status_filter.lower()
            == "true"
        )

        clauses.append(
            f"status = {status_value}"
        )

    # ============================================================
    # USER ID
    # ============================================================
    #
    # Example:
    #
    # /ad-properties/performance/?user_id=249
    #
    # Generates:
    #
    # user_id = 249
    #
    # ============================================================

    if user_id:

        try:

            user_id = int(user_id)

            clauses.append(
                f"user_id = {user_id}"
            )

        except (
            ValueError,
            TypeError
        ):

            return [], 0

    # ============================================================
    # SEARCH
    # ============================================================

    try:

        search_options = {

            "attributesToRetrieve":
                MEILI_AD_PROPERTY_DISPLAYED,

            "offset":
                actual_offset,

            "limit":
                actual_page_size,

            "matchingStrategy": (
                "all"
                if len(
                    re.findall(
                        r"\w+",
                        search_query or ""
                    )
                ) > 1
                else "last"
            ),
        }

        # ========================================================
        # ADD FILTER
        # ========================================================

        if clauses:

            search_options["filter"] = clauses

        # ========================================================
        # MEILISEARCH REQUEST
        # ========================================================

        result = index.search(
            search_query or "",
            search_options
        )

        # ========================================================
        # HITS
        # ========================================================

        hits = result.get(
            "hits",
            []
        )

        # ========================================================
        # SORT BY PROPERTY ID DESC
        # ========================================================

        hits.sort(
            key=lambda item: int(
                item.get(
                    "property_id",
                    0
                )
            ),
            reverse=True
        )

        # ========================================================
        # TOTAL COUNT
        # ========================================================

        total_count = (
            result.get(
                "estimatedTotalHits"
            )
            or result.get(
                "nbHits"
            )
            or len(hits)
        )

        # ========================================================
        # RETURN
        # ========================================================

        return (
            hits[:actual_page_size],
            total_count
        )

    except Exception as exc:

        print(
            "Meilisearch AdProperty search error:",
            str(exc)
        )

        return None, None




def perform_db_search_ad_properties(search_query, property_type, type_filter,
                                    location, displaying_pannels,priority,
                                    admin_status, status_filter,
                                    actual_offset, actual_page_size,
                                    category_name='', city='', posted_by='',
                                    user_id=''):
    queryset = AdProperty.objects.all().order_by('-property_id')
    if property_type:
        queryset = queryset.filter(property_type__iexact=property_type)
    if type_filter:
        queryset = queryset.filter(type__iexact=type_filter)
    if location:
        queryset = queryset.filter(location__icontains=location)
    if category_name:
        queryset = queryset.filter(category_id__category__iexact=category_name)
    if city:
        queryset = queryset.filter(city__icontains=city)
    if posted_by:
        queryset = queryset.filter(posted_by__iexact=posted_by)
    if user_id:
        queryset = queryset.filter(user_id_id=user_id)
    if admin_status and admin_status != 'All':
        queryset = queryset.filter(Admin_status__iexact=admin_status)
    if status_filter != '':
        queryset = queryset.filter(status=status_filter.lower() == 'true')
    if displaying_pannels:
        queryset = queryset.filter(displaying_pannels__contains=[displaying_pannels])
    if priority:
        queryset = queryset.filter(priority=priority)

    if search_query:
        queryset = queryset.filter(
            Q(property_name__icontains=search_query)
            | Q(property_type__icontains=search_query)
            | Q(type__icontains=search_query)
            | Q(address__icontains=search_query)
            | Q(city__icontains=search_query)
            | Q(location__icontains=search_query)
            | Q(landmark__icontains=search_query)
            | Q(description__icontains=search_query)
            | Q(tags__icontains=search_query)
            | Q(posted_by__icontains=search_query)
            | Q(Admin_status__icontains=search_query)
            | Q(category_id__category__icontains=search_query)
            | Q(user_id__first_name__icontains=search_query)
            | Q(user_id__last_name__icontains=search_query)
        )

    has_filters = any((
        search_query,
        property_type,
        type_filter,
        location,
        displaying_pannels,
        priority,
        admin_status and admin_status != 'All',
        status_filter,
        category_name,
        city,
        posted_by,
        user_id,
    ))
    if not has_filters:
        total_count = get_total_ad_properties_count()
    else:
        count_cache_key = versioned_cache_key(
            "ad_property_count_" + json.dumps({
                'search': search_query,
                'property_type': property_type,
                'type': type_filter,
                'location': location,
                'displaying_pannels': displaying_pannels,
                'priority': priority,
                'Admin_status': admin_status,
                'status': status_filter,
                'category': category_name,
                'city': city,
                'posted_by': posted_by,
                'user_id': user_id,
            }, sort_keys=True),
            'ad_properties',
        )
        cached_count = cache_manager.get(count_cache_key)
        if cached_count is not None:
            total_count = int(cached_count)
        else:
            total_count = queryset.count()
            cache_manager.set(count_cache_key, total_count, 3600)

    # Select IDs first so MySQL can use the primary-key order/limit without
    # scanning and filesorting the wide joined parent table.
    page_ids = list(
        queryset.order_by('-property_id').values_list(
            'property_id', flat=True
        )[actual_offset:actual_offset + actual_page_size]
    )
    if not page_ids:
        return [], total_count

    properties = queryset.filter(property_id__in=page_ids).select_related(
        'user_id', 'category_id'
    ).prefetch_related(
        'hero_images', 'builder_details',
        'configurations__floor_plan_images',
        'location_advantages', 'property_highlights',
        'property_amenities', 'specifications', 'brochures',
    ).order_by(
        Case(
            *[
                When(property_id=property_id, then=position)
                for position, property_id in enumerate(page_ids)
            ],
            output_field=IntegerField(),
        )
    )
    return properties, total_count



@method_decorator(csrf_exempt, name='dispatch')
class PropertyCatView(APIView):

    def get(self, request, pk=None):
        try:
            if pk:
                category = Property_Cat.objects.get(pk=pk)
                serializer = Property_CatSerializer(category)
                return Response(serializer.data)
            else:
                categories = Property_Cat.objects.all()
                serializer = Property_CatSerializer(categories, many=True)
                return Response(serializer.data)
        except Exception as e:
            return Response({'error': str(e)})

    @extend_schema(request=Property_CatSerializer)
    def post(self, request):        
        category = request.data.get('category')
        category_type = request.data.get('category_type')
        if Property_Cat.objects.filter(category=category, category_type=category_type).exists():
            return Response({'error': 'This category already exists.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            serializer = Property_CatSerializer(data=request.data)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Category created successfully', 'data': serializer.data}, status=status.HTTP_201_CREATED)
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @extend_schema(request=Property_CatSerializer)
    def put(self, request, pk):
        try:
            category = Property_Cat.objects.get(pk=pk)
            serializer = Property_CatSerializer(category, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response({'message': 'Category updated successfully', 'data': serializer.data})
            return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        except Property_Cat.DoesNotExist:
            return Response({'error': 'Category not found'})
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def delete(self, request, pk):
        try:
            category = Property_Cat.objects.get(pk=pk)
            category.delete()
            return Response({'message': 'Category deleted successfully'})
        except Property_Cat.DoesNotExist:
            return Response({'error': 'Category not found'})
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@method_decorator(csrf_exempt, name='dispatch')
class PropertyAPIView(APIView):


    def get(self, request, pk=None):
        try:
            if pk:
                property_obj = Property.objects.get(pk=pk)
                serializer = PropertySerializer(property_obj)
                return Response(serializer.data)
            
            # Get pagination parameters
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            chunk = int(request.GET.get('chunk', 100))
            offset = (page - 1) * page_size
            posted_by = request.GET.get('posted_by', None)
            exclude_posted_by = request.GET.get('exclude_posted_by', None)
            
            # Get filtering parameters
            property_type_filter = request.GET.get('property_type', '')
            type_filter = request.GET.get('type', '')
            category_name_filter = request.GET.get('category_name', '')
            search_query = request.GET.get('search_query') or request.GET.get('search') or ''
            
            print('category_name_filter', category_name_filter)
            # Get price filters
            price_min = request.GET.get('price_min')
            price_max = request.GET.get('price_max')
            exclude_role = request.GET.get('exclude_role')
            admin_status = request.GET.get('Admin_status') or 'All'
            
            print('exclude_role', exclude_role)
            print('posted_by', posted_by)
            print('admin_status', admin_status)
            # Determine cache key with price filters and posted_by
            cache_key_suffix = f"_{price_min}_{price_max}_{exclude_role}_{posted_by}_{exclude_posted_by}_{category_name_filter}_{admin_status}"
            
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
            if search_query:
                cache_key = build_property_cache_key(search_query, property_type_filter, type_filter, category_name_filter, page, page_size, chunk, chunk_number) + cache_key_suffix
            else:
                safe_prop_type = property_type_filter.replace(' ', '_').replace('/', '_') if property_type_filter else 'all'
                safe_type = type_filter.replace(' ', '_').replace('/', '_') if type_filter else 'all'
                safe_category = category_name_filter.replace(' ', '_').replace('/', '_') if category_name_filter else 'all'
                if page_size > 100 and request.GET.get('chunk_number') is not None:
                    cache_key = f"property_list_{page}_{page_size}_{chunk}_{chunk_number}_{safe_prop_type}_{safe_type}_{safe_category}" + cache_key_suffix
                else:
                    cache_key = f"property_list_{page}_{page_size}_{safe_prop_type}_{safe_type}_{safe_category}" + cache_key_suffix

            cache_key = versioned_cache_key(cache_key, "properties")

            # Try to get from cache
            cached_data = cache_manager.get(cache_key)
            if cached_data:
                try:
                    return Response(json.loads(cached_data), status=status.HTTP_200_OK)
                except (json.JSONDecodeError, TypeError):
                    pass

            if search_query:
                data, total_count = perform_meilisearch_properties(
                    search_query, property_type_filter, type_filter, category_name_filter, actual_offset, actual_page_size,
                    price_min=price_min, price_max=price_max, exclude_role=exclude_role, posted_by=posted_by, exclude_posted_by=exclude_posted_by, admin_status=admin_status
                )
                if data is None:
                    data, total_count = perform_db_search_properties(
                        search_query, property_type_filter, type_filter, category_name_filter, actual_offset, actual_page_size,
                        price_min=price_min, price_max=price_max, exclude_role=exclude_role, posted_by=posted_by, exclude_posted_by=exclude_posted_by, admin_status=admin_status
                    )
            else:
                # Apply base filters and compute counts (ordered by newest `property_id` first)
                queryset = Property.objects.all().order_by('-property_id')

                if exclude_role:
                    queryset = queryset.exclude(user_id__role=exclude_role)

                queryset = queryset.select_related('user_id', 'category_id').only(
                    'property_id', 'property_name', 'location', 'posted_by', 'property_type', 
                    'type', 'facing', 'site_area', 'price', 'units', 'mobile_no',
                    'user_id__first_name', 'user_id__last_name', 'user_id__mobile_no', 'user_id__email',
                    'category_id__category', 'Admin_status'
                )

                if property_type_filter:
                    queryset = queryset.filter(property_type__iexact=property_type_filter)
                if category_name_filter:
                    queryset = queryset.filter(category_id__category__iexact=category_name_filter)
                if type_filter:
                    queryset = queryset.filter(type__iexact=type_filter)

                # Apply posted_by / exclude_posted_by filter if provided
                if posted_by:
                    queryset = queryset.filter(posted_by__iexact=posted_by)
                if exclude_posted_by:
                    queryset = queryset.exclude(posted_by__iexact=exclude_posted_by)

                # Add Admin_status filter if provided
                if admin_status and admin_status != 'All':
                    queryset = queryset.filter(Admin_status__iexact=admin_status)

                # Add price filters to base query if provided without search
                if price_min is not None:
                    queryset = queryset.filter(price__gte=price_min)
                if price_max is not None:
                    queryset = queryset.filter(price__lte=price_max)

                # Compute total_count: if any limiting filter is present, recalc
                if price_min or price_max or posted_by or exclude_role or property_type_filter or type_filter or (admin_status and admin_status != 'All'):
                    total_count = queryset.count()
                else:
                    total_count = get_total_properties_count_fast()

                objs = queryset[actual_offset:actual_offset + actual_page_size]
                serializer = PropertySerializer(objs, many=True)
                data = serializer.data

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
                }
            }
            
            # Cache the result
            try:
                response_json = json.dumps(response_data, default=str)
                cache_manager.set(cache_key, response_json, timeout=300)
            except Exception:
                pass
            
            return Response(response_data, status=status.HTTP_200_OK)

        except Property.DoesNotExist:
            return Response({'error': 'Property not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @staticmethod
    def _parse_collection(data, key):
        value = data.get(key, [])
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                raise ValueError(f"{key} must contain valid JSON.")
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list):
            raise ValueError(f"{key} must be a list or object.")
        return value

    @staticmethod
    def _validate_rows(model, rows, label, update=False):
        validated = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"{label} entries must be objects.")
            row = dict(row)
            pk = row.pop("id", None)
            row.pop("property", None)
            row.pop("created_at", None)
            if update and pk is None:
                raise ValueError(f"{label} update requires id.")
            if not update and pk is not None:
                raise ValueError(f"{label} new records must not contain id.")
            serializer_class = PropertyHighlightSerializer if model is PropertyHighlight else PropertyAmenitySerializer
            serializer = serializer_class(data=row, partial=update)
            serializer.is_valid(raise_exception=True)
            validated.append((pk, serializer.validated_data))
        return validated

    @staticmethod
    def _apply_child_changes(property_obj, model, create_rows, update_rows, delete_ids):
        if not isinstance(delete_ids, list):
            raise ValueError("Delete IDs must be a JSON list.")
        parsed_delete_ids = []
        for pk in delete_ids:
            try:
                parsed_delete_ids.append(int(pk))
            except (TypeError, ValueError):
                raise ValueError("Delete IDs must be integers.")
        if len(set(parsed_delete_ids)) != len(parsed_delete_ids):
            raise ValueError("Duplicate delete IDs are not allowed.")
        created = PropertyAPIView._validate_rows(model, create_rows, model.__name__)
        updated = PropertyAPIView._validate_rows(model, update_rows, model.__name__, update=True)
        update_ids = [int(pk) for pk, _ in updated]
        if len(set(update_ids)) != len(update_ids) or set(update_ids) & set(parsed_delete_ids):
            raise ValueError("Duplicate or conflicting update/delete IDs.")
        existing_ids = set(model.objects.filter(property=property_obj, id__in=update_ids + parsed_delete_ids).values_list('id', flat=True))
        if existing_ids != set(update_ids + parsed_delete_ids):
            raise ValueError(f"One or more {model.__name__} IDs do not belong to this property.")
        model.objects.filter(property=property_obj, id__in=parsed_delete_ids).delete()
        for pk, fields in updated:
            model.objects.filter(property=property_obj, id=pk).update(**fields)
        for _, fields in created:
            model.objects.create(property=property_obj, **fields)

    @extend_schema(request=PropertySerializer)
    def post(self, request):
        from rest_framework.exceptions import ValidationError
        try:
            highlights = self._parse_collection(request.data, 'New_Highlight')
            amenities = self._parse_collection(request.data, 'New_Amenity')
            # Support natural names on create as well.
            if 'New_Highlight' not in request.data:
                highlights = self._parse_collection(request.data, 'property_highlights')
            if 'New_Amenity' not in request.data:
                amenities = self._parse_collection(request.data, 'property_amenities')
            self._validate_rows(PropertyHighlight, highlights, 'New_Highlight')
            self._validate_rows(PropertyAmenity, amenities, 'New_Amenity')
            payload = request.data.copy()
            payload['status'] = True
            with transaction.atomic():
                serializer = PropertySerializer(data=payload)
                serializer.is_valid(raise_exception=True)
                property_obj = serializer.save()
                self._apply_child_changes(property_obj, PropertyHighlight, highlights, [], [])
                self._apply_child_changes(property_obj, PropertyAmenity, amenities, [], [])
            update_total_properties_count(1)
            bump_cache_version("properties")
            try:
                from users.tasks import create_property_notifications, _create_property_notifications
                try:
                    create_property_notifications.delay(property_obj.pk)
                except Exception:
                    threading.Thread(target=_create_property_notifications, args=(property_obj.pk,), daemon=True).start()
            except Exception:
                pass
            property_obj.refresh_from_db()
            return Response({'message': 'Property created successfully', 'data': PropertySerializer(property_obj).data}, status=201)
        except (ValueError, ValidationError) as exc:
            return Response({'error': str(exc)}, status=400)

    @extend_schema(request=PropertySerializer)
    def put(self, request, pk):
        from rest_framework.exceptions import ValidationError
        try:
            create_h = self._parse_collection(request.data, 'New_Highlight')
            update_h = self._parse_collection(request.data, 'Update_exist_Highlight')
            delete_h = self._parse_collection(request.data, 'Delete_exist_Highlight')
            create_a = self._parse_collection(request.data, 'New_Amenity')
            update_a = self._parse_collection(request.data, 'Update_exist_Amenity')
            delete_a = self._parse_collection(request.data, 'Delete_exist_Amenity')
            self._validate_rows(PropertyHighlight, create_h, 'New_Highlight')
            self._validate_rows(PropertyHighlight, update_h, 'Update_exist_Highlight', True)
            self._validate_rows(PropertyAmenity, create_a, 'New_Amenity')
            self._validate_rows(PropertyAmenity, update_a, 'Update_exist_Amenity', True)
            deleted_images = request.data.get('deleted_image_ids', '')
            if isinstance(deleted_images, str):
                deleted_images = [int(i.strip()) for i in deleted_images.split(',') if i.strip()]
            elif not isinstance(deleted_images, list):
                raise ValueError('deleted_image_ids must be a list or comma-separated IDs.')
            with transaction.atomic():
                property_obj = Property.objects.select_for_update().get(pk=pk)
                if set(Property_images.objects.filter(property=property_obj, id__in=deleted_images).values_list('id', flat=True)) != set(deleted_images):
                    raise ValueError('One or more image IDs do not belong to this property.')
                serializer = PropertySerializer(property_obj, data=request.data, partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save()
                self._apply_child_changes(property_obj, PropertyHighlight, create_h, update_h, delete_h)
                self._apply_child_changes(property_obj, PropertyAmenity, create_a, update_a, delete_a)
                # Preserve image additions/deletions; storage cleanup may be handled separately.
                Property_images.objects.filter(property=property_obj, id__in=deleted_images).delete()
                for image in request.FILES.getlist('new_property_images'):
                    Property_images.objects.create(property=property_obj, image=image)
            bump_cache_version("properties")
            return Response({'message': 'Property updated successfully', 'data': PropertySerializer(property_obj).data}, status=200)
        except Property.DoesNotExist:
            return Response({'error': 'Property not found'}, status=404)
        except (ValueError, ValidationError) as exc:
            return Response({'error': str(exc)}, status=400)


    def delete(self, request, pk):
        try:
            property_obj = Property.objects.get(pk=pk)
            property_obj.delete()
            
            # Update global count
            update_total_properties_count(-1)
            bump_cache_version("properties")
            
            return Response({'message': 'Property deleted successfully'})
        except Property.DoesNotExist:
            return Response({'error': 'Property not found'}, status=status.HTTP_404_NOT_FOUND)



@method_decorator(csrf_exempt, name='dispatch')
class GetUserProperty(APIView):
    def get(self, request, user_id):        
        try:
            property_obj = Property.objects.filter(user_id=user_id)
            serializer = PropertySerializer(property_obj, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@method_decorator(csrf_exempt, name='dispatch')
class GetPropertyType(APIView):
    def get(self, request, user_id, type):        
        try:
            property_obj = Property.objects.filter(user_id=user_id, type=type)
            serializer = PropertySerializer(property_obj, many=True)
            return Response({'count': property_obj.count(), 'properties': serializer.data}, status=status.HTTP_200_OK)            
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class BulkPropertyUpdateAPIView(APIView):

    @extend_schema(
        request=PropertySerializer(many=True),
        responses=PropertySerializer(many=True)
    )  
    def put(self, request):
        data = request.data

        if not isinstance(data, list):
            return Response({'error': 'Expected a list of property objects'}, status=status.HTTP_400_BAD_REQUEST)

        updated_properties = []
        errors = []

        for item in data:
            pk = item.get('property_id')
            if not pk:
                errors.append({'error': 'property_id is required for each item'})
                continue

            try:
                property_instance = Property.objects.get(pk=pk)
                serializer = PropertySerializer(property_instance, data=item, partial=True)
                if serializer.is_valid():
                    serializer.save()
                    updated_properties.append(serializer.data)
                else:
                    errors.append({'property_id': pk, 'errors': serializer.errors})
            except Property.DoesNotExist:
                errors.append({'property_id': pk, 'error': 'Property not found'})

        response_data = {'updated': updated_properties}
        if errors:
            response_data['errors'] = errors
        if updated_properties:
            bump_cache_version("properties")

        return Response(response_data, status=status.HTTP_200_OK if not errors else status.HTTP_207_MULTI_STATUS)





@method_decorator(csrf_exempt, name='dispatch')
class BoostPropertyAPIView(APIView):

    @extend_schema(request=boostpropertyserializer)    
    def post(self, request):
        try:
            user_id = request.data.get('user_id')

            if not user_id:
                return Response({"status": False, "message": "user_id is required"}, status=status.HTTP_400_BAD_REQUEST)

            properties = Property.objects.filter(user_id=user_id)

            if not properties.exists():
                return Response({"status": False, "message": "No property found for this user"}, status=status.HTTP_404_NOT_FOUND)

            today = timezone.now() + timedelta(hours=5, minutes=30)                            
            properties.update(boost_date=today)
            bump_cache_version("properties")

            serializer = PropertySerializer(properties, many=True)

            return Response({
                "status": True,
                "message": f"Boost date updated to {today} for {properties.count()} properties.",
                "data": serializer.data
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                "status": False,
                "message": f"An error occurred: {str(e)}"
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class PropertyRequestTypeAPIView(APIView):
    """
    API View for Property Requests filtered by looking_for type with pagination and progressive loading
    """
    
    def get(self, request):
        try:
            # Get pagination parameters
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            chunk = int(request.GET.get('chunk', 100))
            offset = (page - 1) * page_size
            
            # Get filtering parameters
            looking_for_filter = request.GET.get('looking_for', '')
            property_type_filter = request.GET.get('property_type', '')
            search_query = request.GET.get('search_query') or request.GET.get('search') or ''
            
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
            cache_key = build_wanted_property_cache_key(search_query, looking_for_filter, property_type_filter, page, page_size, chunk, chunk_number)
            cache_key = versioned_cache_key(cache_key, "property_requests")
            
            # Try to get from cache
            cached_data = cache_manager.get(cache_key)
            if cached_data:
                try:
                    return Response(json.loads(cached_data), status=status.HTTP_200_OK)
                except (json.JSONDecodeError, TypeError):
                    pass

            if search_query:
                data, total_count = perform_meilisearch_property_requests(
                    search_query, looking_for_filter, property_type_filter, actual_offset, actual_page_size
                )
                if data is None:
                    data, total_count = perform_db_search_property_requests(
                        search_query, looking_for_filter, property_type_filter, actual_offset, actual_page_size
                    )
            else:
                # Get total count (fast) with caching — avoid undefined helper calls
                if looking_for_filter and property_type_filter:
                    # cached key for combined filter
                    cache_key_count = versioned_cache_key(
                        f"wanted_search_count_{re.sub(r'[^A-Za-z0-9]+', '_', (search_query or '').lower())}_{looking_for_filter}_{property_type_filter}",
                        "property_requests",
                    )
                    total_count = cache_manager.get(cache_key_count)
                    if total_count is None:
                        total_count = PropertyRequest.objects.filter(looking_for__iexact=looking_for_filter, property_type__iexact=property_type_filter).count()
                        cache_manager.set(cache_key_count, total_count, 3600)
                    else:
                        total_count = int(total_count)
                elif looking_for_filter:
                    total_count = get_looking_for_count(looking_for_filter)
                elif property_type_filter:
                    # cache property_type counts for wanted requests
                    cache_key_pt = versioned_cache_key(
                        f"wanted_property_type_count_{re.sub(r'[^A-Za-z0-9]+', '_', property_type_filter.lower())}",
                        "property_requests",
                    )
                    total_count = cache_manager.get(cache_key_pt)
                    if total_count is None:
                        total_count = PropertyRequest.objects.filter(property_type__iexact=property_type_filter).count()
                        cache_manager.set(cache_key_pt, total_count, 3600)
                    else:
                        total_count = int(total_count)
                else:
                    total_count = get_total_property_requests_count()
                
                # Apply filters (ordered by newest `req_id` first)
                queryset = PropertyRequest.objects.all().order_by('-req_id').select_related('user_id').prefetch_related('pro_loc')
                if looking_for_filter:
                    queryset = queryset.filter(looking_for__iexact=looking_for_filter)
                if property_type_filter:
                    queryset = queryset.filter(property_type__iexact=property_type_filter)
                
                objs = queryset[actual_offset:actual_offset + actual_page_size]
                
                # Use serializer to return complete object with all locations
                serializer = PropertyRequestSerializer(objs, many=True)
                data = serializer.data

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
                }
            }
            
            # Cache the result
            try:
                response_json = json.dumps(response_data, default=str)
                cache_manager.set(cache_key, response_json, timeout=300)
            except Exception:
                pass
            
            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@method_decorator(csrf_exempt, name='dispatch')
class PropertyRequestCRUD(APIView):

    
    def get(self, request, pk=None):
        try:          
            print('PropertyRequestCRUD')  
            if pk:
                obj = PropertyRequest.objects.get(pk=pk)
                serializer = PropertyRequestSerializer(obj)
                return Response(serializer.data, status=status.HTTP_200_OK)
            
            # Get pagination parameters
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            chunk = int(request.GET.get('chunk', 100))
            offset = (page - 1) * page_size

            # Get user_id filter and convert to int, handling trailing slashes
            user_id_param = request.GET.get('user_id', None)
            user_id = None
            if user_id_param:
                try:
                    user_id = int(user_id_param.strip().rstrip('/'))
                except (ValueError, AttributeError):
                    pass

            # Get filtering parameters
            looking_for_filter = request.GET.get('looking_for', '')
            property_type_filter = request.GET.get('property_type', '')
            search_query = request.GET.get('search_query') or request.GET.get('search') or ''
            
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
            cache_key = build_wanted_property_cache_key(search_query, looking_for_filter, property_type_filter, page, page_size, chunk, chunk_number, user_id)
            cache_key = versioned_cache_key(cache_key, "property_requests")

            # Try to get from cache
            cached_data = cache_manager.get(cache_key)
            if cached_data:
                try:
                    return Response(json.loads(cached_data), status=status.HTTP_200_OK)
                except (json.JSONDecodeError, TypeError):
                    pass

            if search_query:
                data, total_count = perform_meilisearch_property_requests(
                    search_query, looking_for_filter, property_type_filter, actual_offset, actual_page_size, user_id
                )
                if data is None:
                    data, total_count = perform_db_search_property_requests(
                        search_query, looking_for_filter, property_type_filter, actual_offset, actual_page_size, user_id
                    )
            else:
                # Get total count (fast)
                total_count = get_total_property_requests_count()

                # Apply filters (ordered by newest `req_id` first)
                queryset = PropertyRequest.objects.all().order_by('-req_id').select_related('user_id').prefetch_related('pro_loc')
                if user_id:
                    queryset = queryset.filter(user_id=user_id)
                    total_count = queryset.count()
                if looking_for_filter:
                    queryset = queryset.filter(looking_for__iexact=looking_for_filter)
                    total_count = queryset.count()
                if property_type_filter:
                    queryset = queryset.filter(property_type__iexact=property_type_filter)
                    total_count = queryset.count()
                
                objs = queryset[actual_offset:actual_offset + actual_page_size]
                
                # Use serializer to return complete object with all locations
                serializer = PropertyRequestSerializer(objs, many=True)
                data = serializer.data

            print('PropertyRequestSerializer 2')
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
                }
            }
            
            # Cache the result
            try:
                response_json = json.dumps(response_data, default=str)
                cache_manager.set(cache_key, response_json, timeout=300)
            except Exception:
                pass
            
            return Response(response_data, status=status.HTTP_200_OK)

        except PropertyRequest.DoesNotExist:
            return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @extend_schema(request=PropertyRequestSerializer)    
    def post(self, request):
        try:
            serializer = PropertyRequestSerializer(data=request.data)
            if serializer.is_valid():

                req_rec = serializer.save()

                # Update global counts for property requests
                update_total_property_requests_count(1)
                if req_rec.looking_for:
                    update_looking_for_count(req_rec.looking_for, 1)
                bump_cache_version("property_requests")

                all_users = User.objects.all().exclude(user_id=req_rec.user_id_id)

                for i in all_users:
                    notifications.objects.create(
                        message_sender=req_rec.user_id,
                        message_receiver=i,
                        notification_type="general",
                        message=f"Property requested by {req_rec.user_id.username}",
                        action_from_table="PropertyRequest", 
                        action_tbl_id=str(req_rec.pk)
                    )

                return Response(serializer.data, status=status.HTTP_201_CREATED)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @extend_schema(request=PropertyRequestSerializer)
    def put(self, request, pk):
        try:
            obj = PropertyRequest.objects.get(pk=pk)

            # ---------- HANDLE DELETED LOCATIONS ----------
            deleted_location_ids = request.data.get('deleted_location_ids', '')
            deleted_location_ids = [
                int(i.strip()) for i in deleted_location_ids.split(',')
                if i.strip().isdigit()
            ]

            for loc_id in deleted_location_ids:
                try:
                    loc_obj = PropertyRequestLocations.objects.get(loc_id=loc_id, req_id=obj)
                    loc_obj.delete()
                except PropertyRequestLocations.DoesNotExist:
                    return Response(
                        {"error": f"Location ID {loc_id} not found for this request"},
                        status=status.HTTP_404_NOT_FOUND
                    )

            # ---------- PARTIAL UPDATE (this will also handle new_locations via serializer.update) ----------
            serializer = PropertyRequestSerializer(obj, data=request.data, partial=True)

            if serializer.is_valid():
                serializer.save()
                bump_cache_version("property_requests")
                return Response(serializer.data, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except PropertyRequest.DoesNotExist:
            return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    
    
    def delete(self, request, pk):
        try:
            obj = PropertyRequest.objects.get(pk=pk)
            
            # Store looking_for type before deletion for count update
            looking_for_type = obj.looking_for
            
            obj.delete()
            
            # Update global counts for property requests
            update_total_property_requests_count(-1)
            if looking_for_type:
                update_looking_for_count(looking_for_type, -1)
            bump_cache_version("property_requests")
            
            return Response({"message": "Deleted successfully"}, status=status.HTTP_200_OK)

        except PropertyRequest.DoesNotExist:
            return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@method_decorator(csrf_exempt, name='dispatch')
class ResponsePropertyRequestCRUD(APIView):
    
    @extend_schema(request=ResponsePropertyRequestSerializer)    
    def post(self, request):
        try:
            serializer = ResponsePropertyRequestSerializer(data=request.data)
            if serializer.is_valid():

                res_rec = serializer.save()

                notifications.objects.create(
                    message_sender=res_rec.user_id,
                    message_receiver=res_rec.req_id.user_id,                        
                    notification_type="general",
                    message=f"{res_rec.user_id.username} if responded to Property request",
                    action_from_table="ResponsePropertyRequest", 
                    action_tbl_id=str(res_rec.pk)
                )


                return Response(serializer.data, status=status.HTTP_201_CREATED)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    
    def get(self, request, pk=None):
        try:
            if pk:
                obj = ResponsePropertyRequest.objects.get(pk=pk)
                serializer = ResponsePropertyRequestSerializer(obj)
                return Response(serializer.data, status=status.HTTP_200_OK)

            objs = ResponsePropertyRequest.objects.all()
            serializer = ResponsePropertyRequestSerializer(objs, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        except ResponsePropertyRequest.DoesNotExist:
            return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @extend_schema(request=ResponsePropertyRequestSerializer)    
    def put(self, request, pk):
        try:
            obj = ResponsePropertyRequest.objects.get(pk=pk)
            serializer = ResponsePropertyRequestSerializer(obj, data=request.data, partial=True)

            if serializer.is_valid():
                serializer.save()
                return Response(serializer.data, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except ResponsePropertyRequest.DoesNotExist:
            return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    
    def delete(self, request, pk):
        try:
            obj = ResponsePropertyRequest.objects.get(pk=pk)
            obj.delete()
            return Response({"message": "Deleted successfully"}, status=status.HTTP_200_OK)

        except ResponsePropertyRequest.DoesNotExist:
            return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



# @method_decorator(csrf_exempt, name='dispatch')
# class BankAuctionPropertyView(APIView):

#     def get(self, request, pk=None):
#         try:
#             if pk:
#                 obj = BankAuctionProperty.objects.get(pk=pk)
#                 serializer = BankAuctionPropertySerializer(obj)
#                 return Response(serializer.data)
            
#             # Get pagination parameters
#             page = int(request.GET.get('page', 1))
#             page_size = int(request.GET.get('page_size', 20))
#             chunk = int(request.GET.get('chunk', 100))
#             offset = (page - 1) * page_size
            
#             # Get filtering parameters
#             property_type_filter = request.GET.get('property_type', '')
#             search_query = request.GET.get('search_query') or request.GET.get('search') or ''
            
#             # Validate page_size
#             allowed_page_sizes = [10, 20, 30, 40, 50, 100, 500, 1000, 5000]
#             if page_size not in allowed_page_sizes:
#                 page_size = 20
            
#             if page_size > 100 and request.GET.get('chunk_number') is not None:
#                 actual_page_size = chunk
#                 chunk_number = int(request.GET.get('chunk_number', 0))
#                 actual_offset = offset + (chunk_number * chunk)
#             else:
#                 actual_page_size = page_size
#                 actual_offset = offset
#                 chunk_number = 0

#             # Determine cache key
#             if search_query:
#                 cache_key = build_bank_search_cache_key(search_query, property_type_filter, page, page_size, chunk, chunk_number)
#             else:
#                 safe_type = property_type_filter.replace(' ', '_').replace('/', '_') if property_type_filter else 'all'
#                 if page_size > 100 and request.GET.get('chunk_number') is not None:
#                     cache_key = f"bank_list_{page}_{page_size}_{chunk}_{chunk_number}_{safe_type}"
#                 else:
#                     cache_key = f"bank_list_{page}_{page_size}_{safe_type}"

#             cache_key = versioned_cache_key(cache_key, "bank_auction_properties")

#             # Try to get from cache
#             cached_data = cache_manager.get(cache_key)
#             if cached_data:
#                 try:
#                     return Response(json.loads(cached_data), status=status.HTTP_200_OK)
#                 except (json.JSONDecodeError, TypeError):
#                     pass

#             if search_query:
#                 data, total_count = perform_meilisearch_bank_properties(
#                     search_query, property_type_filter, actual_offset, actual_page_size
#                 )
#                 if data is None:
#                     data, total_count = perform_db_search_bank_properties(
#                         search_query, property_type_filter, actual_offset, actual_page_size
#                     )
#             else:
#                 # Get total count (fast)
#                 total_count = get_total_bank_auction_properties_count()
                
#                 # Apply type filter if provided
#                 queryset = BankAuctionProperty.objects.all().order_by('-bankprop_id')
#                 if property_type_filter:
#                     queryset = queryset.filter(property_type__icontains=property_type_filter)
#                     total_count = queryset.count() # Recalculate if filtered
                
#                 objs = queryset[actual_offset:actual_offset + actual_page_size]
#                 serializer = BankAuctionPropertySerializer(objs, many=True)
#                 data = serializer.data

#             total_pages = (total_count + page_size - 1) // page_size
#             has_next = page < total_pages
#             has_previous = page > 1
            
#             response_data = {
#                 'data': data,
#                 'pagination': {
#                     'current_page': page,
#                     'page_size': page_size,
#                     'total_count': total_count,
#                     'total_pages': total_pages,
#                     'has_next': has_next,
#                     'has_previous': has_previous,
#                     'next_page': page + 1 if has_next else None,
#                     'previous_page': page - 1 if has_previous else None,
#                 }
#             }
            
#             # Cache the result
#             try:
#                 response_json = json.dumps(response_data, default=str)
#                 cache_manager.set(cache_key, response_json, timeout=300)
#             except Exception:
#                 pass
            
#             return Response(response_data, status=status.HTTP_200_OK)

#         except BankAuctionProperty.DoesNotExist:
#             return Response({'error': 'Record not found'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @extend_schema(request=BankAuctionPropertySerializer)
#     def post(self, request):
#         try:
#             serializer = BankAuctionPropertySerializer(data=request.data)
#             if serializer.is_valid():
#                 serializer.save()
#                 # Update global count
#                 update_total_bank_auction_properties_count(1)
#                 bump_cache_version("bank_auction_properties")
#                 return Response(
#                     {'message': 'Auction property created successfully', 'data': serializer.data},
#                     status=status.HTTP_201_CREATED
#                 )
#             return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @extend_schema(request=BankAuctionPropertySerializer)
#     def put(self, request, pk):
#         try:
#             obj = BankAuctionProperty.objects.get(pk=pk)

#             # -------- DELETE DOCUMENTS --------
#             deleted_doc_ids = request.data.get("deleted_doc_ids", "")
#             deleted_doc_ids = [
#                 int(x.strip()) for x in deleted_doc_ids.split(",") if x.strip().isdigit()
#             ]

#             for doc_id in deleted_doc_ids:
#                 try:
#                     doc_obj = BankAuctionPropertyDocs.objects.get(doc_id=doc_id, bankpro_id=obj)
#                     doc_obj.delete()
#                 except BankAuctionPropertyDocs.DoesNotExist:
#                     return Response(
#                         {"error": f"Document ID {doc_id} not found for this property"},
#                         status=status.HTTP_404_NOT_FOUND
#                     )


#             serializer = BankAuctionPropertySerializer(obj, data=request.data, partial=True)

#             if serializer.is_valid():
#                 serializer.save()
#                 bump_cache_version("bank_auction_properties")
#                 return Response(
#                     {'message': 'Auction property updated successfully', 'data': serializer.data},
#                     status=status.HTTP_200_OK
#                 )
#             return Response({'error': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

#         except BankAuctionProperty.DoesNotExist:
#             return Response({'error': 'Record not found'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     def delete(self, request, pk):
#         try:
#             obj = BankAuctionProperty.objects.get(pk=pk)
#             obj.delete()
#             # Update global count
#             update_total_bank_auction_properties_count(-1)
#             bump_cache_version("bank_auction_properties")
#             return Response({'message': 'Auction property deleted successfully'}, status=status.HTTP_200_OK)

#         except BankAuctionProperty.DoesNotExist:
#             return Response({'error': 'Record not found'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




# @method_decorator(csrf_exempt, name='dispatch')
# class BankAuctionPropertyView(APIView):

#     # ==========================================================
#     # GET COLLECTION PARSER
#     # ==========================================================

#     @staticmethod
#     def _parse_collection(data, key):

#         value = data.get(key, [])

#         if isinstance(value, str):
#             try:
#                 value = json.loads(value)
#             except (ValueError, TypeError):
#                 raise ValueError(
#                     f"{key} must contain valid JSON."
#                 )

#         if isinstance(value, dict):
#             value = [value]

#         if not isinstance(value, list):
#             raise ValueError(
#                 f"{key} must be a list or object."
#             )

#         return value

#     # ==========================================================
#     # VALIDATE HIGHLIGHTS / AMENITIES
#     # ==========================================================

#     @staticmethod
#     def _validate_rows(model, rows, label, update=False):

#         validated = []

#         for row in rows:

#             if not isinstance(row, dict):
#                 raise ValueError(
#                     f"{label} entries must be objects."
#                 )

#             row = dict(row)

#             pk = row.pop('id', None)

#             row.pop('bankpro_id', None)
#             row.pop('created_at', None)

#             if update and pk is None:
#                 raise ValueError(
#                     f"{label} update requires id."
#                 )

#             if not update and pk is not None:
#                 raise ValueError(
#                     f"{label} new records must not contain id."
#                 )

#             serializer_class = (
#                 BankAuctionPropertyHighlightSerializer
#                 if model == BankAuctionPropertyHighlight
#                 else BankAuctionPropertyAmenitySerializer
#             )

#             serializer = serializer_class(
#                 data=row,
#                 partial=update
#             )

#             serializer.is_valid(raise_exception=True)

#             validated.append(
#                 (pk, serializer.validated_data)
#             )

#         return validated

#     # ==========================================================
#     # CREATE / UPDATE / DELETE CHILD RECORDS
#     # ==========================================================

#     @staticmethod
#     def _apply_child_changes(
#         bank_obj,
#         model,
#         create_rows,
#         update_rows,
#         delete_ids
#     ):

#         if not isinstance(delete_ids, list):
#             raise ValueError(
#                 "Delete IDs must be a JSON list."
#             )

#         # Convert delete IDs into integers
#         parsed_delete_ids = []

#         for pk in delete_ids:

#             try:
#                 parsed_delete_ids.append(int(pk))
#             except (TypeError, ValueError):
#                 raise ValueError(
#                     "Delete IDs must be integers."
#                 )

#         # Prevent duplicate delete IDs
#         if len(set(parsed_delete_ids)) != len(parsed_delete_ids):
#             raise ValueError(
#                 "Duplicate delete IDs are not allowed."
#             )

#         # Validate create records
#         created = BankAuctionPropertyView._validate_rows(
#             model,
#             create_rows,
#             model.__name__
#         )

#         # Validate update records
#         updated = BankAuctionPropertyView._validate_rows(
#             model,
#             update_rows,
#             model.__name__,
#             update=True
#         )

#         update_ids = []

#         for pk, fields in updated:

#             try:
#                 update_ids.append(int(pk))
#             except (TypeError, ValueError):
#                 raise ValueError(
#                     "Update IDs must be integers."
#                 )

#         # Prevent duplicate update IDs
#         if len(set(update_ids)) != len(update_ids):
#             raise ValueError(
#                 "Duplicate update IDs are not allowed."
#             )

#         # Prevent same ID in update and delete
#         if set(update_ids) & set(parsed_delete_ids):
#             raise ValueError(
#                 "Same ID cannot be updated and deleted."
#             )

#         # Check ownership
#         requested_ids = update_ids + parsed_delete_ids

#         existing_ids = set(
#             model.objects.filter(
#                 bankpro_id=bank_obj,
#                 id__in=requested_ids
#             ).values_list('id', flat=True)
#         )

#         if existing_ids != set(requested_ids):
#             raise ValueError(
#                 f"One or more {model.__name__} IDs "
#                 "do not belong to this bank auction property."
#             )

#         # DELETE
#         if parsed_delete_ids:

#             model.objects.filter(
#                 bankpro_id=bank_obj,
#                 id__in=parsed_delete_ids
#             ).delete()

#         # UPDATE
#         for pk, fields in updated:

#             model.objects.filter(
#                 bankpro_id=bank_obj,
#                 id=int(pk)
#             ).update(**fields)

#         # CREATE
#         for _, fields in created:

#             model.objects.create(
#                 bankpro_id=bank_obj,
#                 **fields
#             )

#     # ==========================================================
#     # DOCUMENT ID PARSER
#     # ==========================================================

#     @staticmethod
#     def _parse_document_ids(data):

#         value = data.get('deleted_doc_ids', [])

#         if value in (None, ''):
#             return []

#         if isinstance(value, str):

#             try:
#                 if value.strip().startswith('['):
#                     value = json.loads(value)
#                 else:
#                     value = [
#                         item.strip()
#                         for item in value.split(',')
#                         if item.strip()
#                     ]
#             except (ValueError, TypeError):
#                 raise ValueError(
#                     "Invalid deleted_doc_ids format."
#                 )

#         if not isinstance(value, list):
#             raise ValueError(
#                 "deleted_doc_ids must be a list or comma-separated IDs."
#             )

#         try:
#             ids = [int(item) for item in value]
#         except (ValueError, TypeError):
#             raise ValueError(
#                 "Document IDs must be integers."
#             )

#         if any(pk <= 0 for pk in ids):
#             raise ValueError(
#                 "Document IDs must be positive integers."
#             )

#         if len(ids) != len(set(ids)):
#             raise ValueError(
#                 "Duplicate document IDs are not allowed."
#             )

#         return ids

#     # ==========================================================
#     # GET API
#     # ==========================================================

#     def get(self, request, pk=None):

#         try:

#             # GET SINGLE PROPERTY
#             if pk:

#                 obj = (
#                     BankAuctionProperty.objects
#                     .prefetch_related(
#                         'bank_property_highlights',
#                         'bank_property_amenities',
#                         'bank_pro_doc'
#                     )
#                     .get(pk=pk)
#                 )

#                 serializer = BankAuctionPropertySerializer(obj)

#                 return Response(
#                     serializer.data,
#                     status=status.HTTP_200_OK
#                 )

#             # PAGINATION PARAMETERS
#             page = int(request.GET.get('page', 1))
#             page_size = int(request.GET.get('page_size', 20))
#             chunk = int(request.GET.get('chunk', 100))

#             if page < 1 or page_size < 1 or chunk < 1:
#                 raise ValueError(
#                     "Page, page_size and chunk must be positive."
#                 )

#             offset = (page - 1) * page_size

#             # FILTER PARAMETERS
#             property_type_filter = request.GET.get(
#                 'property_type', ''
#             )

#             search_query = (
#                 request.GET.get('search_query')
#                 or request.GET.get('search')
#                 or ''
#             )

#             # VALIDATE PAGE SIZE
#             allowed_page_sizes = [
#                 10, 20, 30, 40, 50,
#                 100, 500, 1000, 5000
#             ]

#             if page_size not in allowed_page_sizes:
#                 page_size = 20
#                 offset = (page - 1) * page_size

#             # CHUNKING
#             if (
#                 page_size > 100
#                 and request.GET.get('chunk_number') is not None
#             ):

#                 actual_page_size = chunk

#                 chunk_number = int(
#                     request.GET.get('chunk_number', 0)
#                 )

#                 if chunk_number < 0:
#                     raise ValueError(
#                         "chunk_number cannot be negative."
#                     )

#                 actual_offset = (
#                     offset + (chunk_number * chunk)
#                 )

#             else:

#                 actual_page_size = page_size
#                 actual_offset = offset
#                 chunk_number = 0

#             # CACHE KEY
#             if search_query:

#                 cache_key = build_bank_search_cache_key(
#                     search_query,
#                     property_type_filter,
#                     page,
#                     page_size,
#                     chunk,
#                     chunk_number
#                 )

#             else:

#                 safe_type = (
#                     property_type_filter
#                     .replace(' ', '_')
#                     .replace('/', '_')
#                     if property_type_filter
#                     else 'all'
#                 )

#                 if (
#                     page_size > 100
#                     and request.GET.get('chunk_number') is not None
#                 ):

#                     cache_key = (
#                         f"bank_list_{page}_{page_size}_"
#                         f"{chunk}_{chunk_number}_{safe_type}"
#                     )

#                 else:

#                     cache_key = (
#                         f"bank_list_{page}_{page_size}_{safe_type}"
#                     )

#             cache_key = versioned_cache_key(
#                 cache_key,
#                 "bank_auction_properties"
#             )

#             # CHECK CACHE
#             cached_data = cache_manager.get(cache_key)

#             if cached_data:

#                 try:
#                     return Response(
#                         json.loads(cached_data),
#                         status=status.HTTP_200_OK
#                     )

#                 except (json.JSONDecodeError, TypeError):
#                     pass

#             # SEARCH USING MEILISEARCH
#             if search_query:

#                 data, total_count = perform_meilisearch_bank_properties(
#                     search_query,
#                     property_type_filter,
#                     actual_offset,
#                     actual_page_size
#                 )

#                 # DATABASE FALLBACK
#                 if data is None:

#                     data, total_count = perform_db_search_bank_properties(
#                         search_query,
#                         property_type_filter,
#                         actual_offset,
#                         actual_page_size
#                     )

#             else:

#                 queryset = (
#                     BankAuctionProperty.objects
#                     .all()
#                     .order_by('-bankprop_id')
#                     .prefetch_related(
#                         'bank_property_highlights',
#                         'bank_property_amenities',
#                         'bank_pro_doc'
#                     )
#                 )

#                 # PROPERTY TYPE FILTER
#                 if property_type_filter:

#                     queryset = queryset.filter(
#                         property_type__icontains=property_type_filter
#                     )

#                     total_count = queryset.count()

#                 else:

#                     total_count = (
#                         get_total_bank_auction_properties_count()
#                     )

#                 # PAGINATION
#                 objs = queryset[
#                     actual_offset:
#                     actual_offset + actual_page_size
#                 ]

#                 serializer = BankAuctionPropertySerializer(
#                     objs,
#                     many=True
#                 )

#                 data = serializer.data

#             # PAGINATION RESPONSE
#             total_pages = (
#                 (total_count + page_size - 1) // page_size
#             )

#             has_next = page < total_pages
#             has_previous = page > 1

#             response_data = {
#                 'data': data,
#                 'pagination': {
#                     'current_page': page,
#                     'page_size': page_size,
#                     'total_count': total_count,
#                     'total_pages': total_pages,
#                     'has_next': has_next,
#                     'has_previous': has_previous,
#                     'next_page': page + 1 if has_next else None,
#                     'previous_page': page - 1 if has_previous else None,
#                 }
#             }

#             # SAVE CACHE
#             try:

#                 response_json = json.dumps(
#                     response_data,
#                     default=str
#                 )

#                 cache_manager.set(
#                     cache_key,
#                     response_json,
#                     timeout=300
#                 )

#             except Exception:
#                 pass

#             return Response(
#                 response_data,
#                 status=status.HTTP_200_OK
#             )

#         except BankAuctionProperty.DoesNotExist:

#             return Response(
#                 {'error': 'Record not found'},
#                 status=status.HTTP_404_NOT_FOUND
#             )

#         except (ValueError, TypeError) as e:

#             return Response(
#                 {'error': str(e)},
#                 status=status.HTTP_400_BAD_REQUEST
#             )

#         except Exception as e:

#             return Response(
#                 {'error': str(e)},
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR
#             )

#     # ==========================================================
#     # POST API - CREATE PROPERTY + HIGHLIGHTS + AMENITIES + DOCS
#     # ==========================================================

#     @extend_schema(request=BankAuctionPropertySerializer)
#     def post(self, request):

#         from rest_framework.exceptions import ValidationError

#         try:

#             # PARSE HIGHLIGHTS
#             highlights = self._parse_collection(
#                 request.data,
#                 'New_Highlight'
#             )

#             # PARSE AMENITIES
#             amenities = self._parse_collection(
#                 request.data,
#                 'New_Amenity'
#             )

#             # VALIDATE HIGHLIGHTS
#             self._validate_rows(
#                 BankAuctionPropertyHighlight,
#                 highlights,
#                 'New_Highlight'
#             )

#             # VALIDATE AMENITIES
#             self._validate_rows(
#                 BankAuctionPropertyAmenity,
#                 amenities,
#                 'New_Amenity'
#             )

#             payload = request.data.copy()

#             payload['status'] = True

#             with transaction.atomic():

#                 serializer = BankAuctionPropertySerializer(
#                     data=payload
#                 )

#                 serializer.is_valid(
#                     raise_exception=True
#                 )

#                 # CREATE PARENT + DOCUMENTS
#                 bank_obj = serializer.save()

#                 # CREATE HIGHLIGHTS
#                 self._apply_child_changes(
#                     bank_obj,
#                     BankAuctionPropertyHighlight,
#                     highlights,
#                     [],
#                     []
#                 )

#                 # CREATE AMENITIES
#                 self._apply_child_changes(
#                     bank_obj,
#                     BankAuctionPropertyAmenity,
#                     amenities,
#                     [],
#                     []
#                 )

#             # UPDATE GLOBAL COUNT
#             update_total_bank_auction_properties_count(1)

#             # INVALIDATE CACHE
#             bump_cache_version(
#                 "bank_auction_properties"
#             )

#             bank_obj.refresh_from_db()

#             return Response(
#                 {
#                     'message': 'Auction property created successfully',
#                     'data': BankAuctionPropertySerializer(
#                         bank_obj
#                     ).data
#                 },
#                 status=status.HTTP_201_CREATED
#             )

#         except (ValueError, ValidationError) as exc:

#             return Response(
#                 {'error': str(exc)},
#                 status=status.HTTP_400_BAD_REQUEST
#             )

#         except Exception as e:

#             return Response(
#                 {'error': str(e)},
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR
#             )

#     # ==========================================================
#     # PUT API - UPDATE PROPERTY + CHILD RECORDS + DOCUMENTS
#     # ==========================================================

#     @extend_schema(request=BankAuctionPropertySerializer)
#     def put(self, request, pk):

#         from rest_framework.exceptions import ValidationError

#         try:

#             # PARSE HIGHLIGHTS
#             create_h = self._parse_collection(
#                 request.data,
#                 'New_Highlight'
#             )

#             update_h = self._parse_collection(
#                 request.data,
#                 'Update_exist_Highlight'
#             )

#             delete_h = self._parse_collection(
#                 request.data,
#                 'Delete_exist_Highlight'
#             )

#             # PARSE AMENITIES
#             create_a = self._parse_collection(
#                 request.data,
#                 'New_Amenity'
#             )

#             update_a = self._parse_collection(
#                 request.data,
#                 'Update_exist_Amenity'
#             )

#             delete_a = self._parse_collection(
#                 request.data,
#                 'Delete_exist_Amenity'
#             )

#             # VALIDATE HIGHLIGHTS
#             self._validate_rows(
#                 BankAuctionPropertyHighlight,
#                 create_h,
#                 'New_Highlight'
#             )

#             self._validate_rows(
#                 BankAuctionPropertyHighlight,
#                 update_h,
#                 'Update_exist_Highlight',
#                 update=True
#             )

#             # VALIDATE AMENITIES
#             self._validate_rows(
#                 BankAuctionPropertyAmenity,
#                 create_a,
#                 'New_Amenity'
#             )

#             self._validate_rows(
#                 BankAuctionPropertyAmenity,
#                 update_a,
#                 'Update_exist_Amenity',
#                 update=True
#             )

#             # PARSE DELETED DOCUMENT IDS
#             deleted_doc_ids = self._parse_document_ids(
#                 request.data
#             )

#             with transaction.atomic():

#                 # LOCK PARENT
#                 bank_obj = (
#                     BankAuctionProperty.objects
#                     .select_for_update()
#                     .get(pk=pk)
#                 )

#                 # VALIDATE DOCUMENT OWNERSHIP
#                 existing_doc_ids = set(
#                     BankAuctionPropertyDocs.objects.filter(
#                         bankpro_id=bank_obj,
#                         doc_id__in=deleted_doc_ids
#                     ).values_list(
#                         'doc_id',
#                         flat=True
#                     )
#                 )

#                 if existing_doc_ids != set(deleted_doc_ids):

#                     raise ValueError(
#                         "One or more document IDs do not belong "
#                         "to this bank auction property."
#                     )

#                 # UPDATE PARENT + ADD NEW DOCUMENTS
#                 serializer = BankAuctionPropertySerializer(
#                     bank_obj,
#                     data=request.data,
#                     partial=True
#                 )

#                 serializer.is_valid(
#                     raise_exception=True
#                 )

#                 serializer.save()

#                 # DELETE DOCUMENTS
#                 if deleted_doc_ids:

#                     BankAuctionPropertyDocs.objects.filter(
#                         bankpro_id=bank_obj,
#                         doc_id__in=deleted_doc_ids
#                     ).delete()

#                 # APPLY HIGHLIGHT CHANGES
#                 self._apply_child_changes(
#                     bank_obj,
#                     BankAuctionPropertyHighlight,
#                     create_h,
#                     update_h,
#                     delete_h
#                 )

#                 # APPLY AMENITY CHANGES
#                 self._apply_child_changes(
#                     bank_obj,
#                     BankAuctionPropertyAmenity,
#                     create_a,
#                     update_a,
#                     delete_a
#                 )

#             # INVALIDATE CACHE
#             bump_cache_version(
#                 "bank_auction_properties"
#             )

#             bank_obj.refresh_from_db()

#             return Response(
#                 {
#                     'message': 'Auction property updated successfully',
#                     'data': BankAuctionPropertySerializer(
#                         bank_obj
#                     ).data
#                 },
#                 status=status.HTTP_200_OK
#             )

#         except BankAuctionProperty.DoesNotExist:

#             return Response(
#                 {'error': 'Record not found'},
#                 status=status.HTTP_404_NOT_FOUND
#             )

#         except (ValueError, ValidationError) as exc:

#             return Response(
#                 {'error': str(exc)},
#                 status=status.HTTP_400_BAD_REQUEST
#             )

#         except Exception as e:

#             return Response(
#                 {'error': str(e)},
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR
#             )

#     # ==========================================================
#     # DELETE API
#     # ==========================================================

#     def delete(self, request, pk):

#         try:

#             with transaction.atomic():

#                 obj = BankAuctionProperty.objects.select_for_update().get(
#                     pk=pk
#                 )

#                 obj.delete()

#             # UPDATE GLOBAL COUNT
#             update_total_bank_auction_properties_count(-1)

#             # INVALIDATE CACHE
#             bump_cache_version(
#                 "bank_auction_properties"
#             )

#             return Response(
#                 {
#                     'message': 'Auction property deleted successfully'
#                 },
#                 status=status.HTTP_200_OK
#             )

#         except BankAuctionProperty.DoesNotExist:

#             return Response(
#                 {'error': 'Record not found'},
#                 status=status.HTTP_404_NOT_FOUND
#             )

#         except Exception as e:

#             return Response(
#                 {'error': str(e)},
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR
#             )



@method_decorator(csrf_exempt, name='dispatch')
class BankAuctionPropertyView(APIView):

    # ==========================================================
    # COLLECTION PARSER
    # ==========================================================

    @staticmethod
    def _parse_collection(data, key, fallback_key=None):

        if key in data:
            value = data.get(key)
        elif fallback_key and fallback_key in data:
            value = data.get(fallback_key)
        else:
            value = []

        if value in (None, ''):
            return []

        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                raise ValueError(
                    f"{key} must contain valid JSON."
                )

        if isinstance(value, dict):
            value = [value]

        if not isinstance(value, list):
            raise ValueError(
                f"{key} must be a list or object."
            )

        return value

    # ==========================================================
    # VALIDATE HIGHLIGHTS / AMENITIES
    # ==========================================================

    @staticmethod
    def _validate_rows(model, rows, label, update=False):

        validated = []

        for row in rows:

            if not isinstance(row, dict):
                raise ValueError(
                    f"{label} entries must be objects."
                )

            row = dict(row)

            pk = row.pop('id', None)

            row.pop('bankpro_id', None)
            row.pop('created_at', None)

            if update and pk is None:
                raise ValueError(
                    f"{label} update requires id."
                )

            if not update and pk is not None:
                raise ValueError(
                    f"{label} new records must not contain id."
                )

            serializer_class = (
                BankAuctionPropertyHighlightSerializer
                if model == BankAuctionPropertyHighlight
                else BankAuctionPropertyAmenitySerializer
            )

            serializer = serializer_class(
                data=row,
                partial=update
            )

            serializer.is_valid(raise_exception=True)

            validated.append(
                (pk, serializer.validated_data)
            )

        return validated

    # ==========================================================
    # CREATE / UPDATE / DELETE CHILD RECORDS
    # ==========================================================

    @staticmethod
    def _apply_child_changes(
        bank_obj,
        model,
        create_rows,
        update_rows,
        delete_ids
    ):

        if not isinstance(delete_ids, list):
            raise ValueError(
                "Delete IDs must be a JSON list."
            )

        # Convert delete IDs into integers
        parsed_delete_ids = []

        for pk in delete_ids:
            try:
                parsed_delete_ids.append(int(pk))
            except (TypeError, ValueError):
                raise ValueError(
                    "Delete IDs must be integers."
                )

        # Prevent duplicate delete IDs
        if len(set(parsed_delete_ids)) != len(parsed_delete_ids):
            raise ValueError(
                "Duplicate delete IDs are not allowed."
            )

        # Validate create records
        created = BankAuctionPropertyView._validate_rows(
            model,
            create_rows,
            model.__name__
        )

        # Validate update records
        updated = BankAuctionPropertyView._validate_rows(
            model,
            update_rows,
            model.__name__,
            update=True
        )

        update_ids = []

        for pk, fields in updated:
            try:
                update_ids.append(int(pk))
            except (TypeError, ValueError):
                raise ValueError(
                    "Update IDs must be integers."
                )

        # Prevent duplicate update IDs
        if len(set(update_ids)) != len(update_ids):
            raise ValueError(
                "Duplicate update IDs are not allowed."
            )

        # Prevent same ID in update and delete
        if set(update_ids) & set(parsed_delete_ids):
            raise ValueError(
                "Same ID cannot be updated and deleted."
            )

        # Check ownership
        requested_ids = update_ids + parsed_delete_ids

        existing_ids = set(
            model.objects.filter(
                bankpro_id=bank_obj,
                id__in=requested_ids
            ).values_list('id', flat=True)
        )

        if existing_ids != set(requested_ids):
            raise ValueError(
                f"One or more {model.__name__} IDs "
                "do not belong to this bank auction property."
            )

        # DELETE
        if parsed_delete_ids:
            model.objects.filter(
                bankpro_id=bank_obj,
                id__in=parsed_delete_ids
            ).delete()

        # UPDATE
        for pk, fields in updated:
            model.objects.filter(
                bankpro_id=bank_obj,
                id=int(pk)
            ).update(**fields)

        # CREATE
        for _, fields in created:
            model.objects.create(
                bankpro_id=bank_obj,
                **fields
            )

    # ==========================================================
    # DOCUMENT ID PARSER
    # ==========================================================

    @staticmethod
    def _parse_document_ids(data):

        value = data.get('deleted_doc_ids', [])

        if value in (None, ''):
            return []

        if isinstance(value, str):
            try:
                if value.strip().startswith('['):
                    value = json.loads(value)
                else:
                    value = [
                        item.strip()
                        for item in value.split(',')
                        if item.strip()
                    ]
            except (ValueError, TypeError):
                raise ValueError(
                    "Invalid deleted_doc_ids format."
                )

        if not isinstance(value, list):
            raise ValueError(
                "deleted_doc_ids must be a list or comma-separated IDs."
            )

        try:
            ids = [int(item) for item in value]
        except (ValueError, TypeError):
            raise ValueError(
                "Document IDs must be integers."
            )

        if any(pk <= 0 for pk in ids):
            raise ValueError(
                "Document IDs must be positive integers."
            )

        if len(ids) != len(set(ids)):
            raise ValueError(
                "Duplicate document IDs are not allowed."
            )

        return ids

    # ==========================================================
    # GET API
    # ==========================================================

    def get(self, request, pk=None):

        try:

            # GET SINGLE PROPERTY
            if pk:

                obj = (
                    BankAuctionProperty.objects
                    .prefetch_related(
                        'bank_property_highlights',
                        'bank_property_amenities',
                        'bank_pro_doc',
                        'bank_property_images',
                    )
                    .get(pk=pk)
                )

                serializer = BankAuctionPropertySerializer(obj)

                return Response(
                    serializer.data,
                    status=status.HTTP_200_OK
                )

            # PAGINATION PARAMETERS
            page = int(request.GET.get('page', 1))
            page_size = int(request.GET.get('page_size', 20))
            chunk = int(request.GET.get('chunk', 100))

            if page < 1 or page_size < 1 or chunk < 1:
                raise ValueError(
                    "Page, page_size and chunk must be positive."
                )

            offset = (page - 1) * page_size

            # FILTER PARAMETERS
            property_type_filter = request.GET.get(
                'property_type', ''
            )

            search_query = (
                request.GET.get('search_query')
                or request.GET.get('search')
                or ''
            )

            # VALIDATE PAGE SIZE
            allowed_page_sizes = [
                10, 20, 30, 40, 50,
                100, 500, 1000, 5000
            ]

            if page_size not in allowed_page_sizes:
                page_size = 20
                offset = (page - 1) * page_size

            # CHUNKING
            if (
                page_size > 100
                and request.GET.get('chunk_number') is not None
            ):

                actual_page_size = chunk

                chunk_number = int(
                    request.GET.get('chunk_number', 0)
                )

                if chunk_number < 0:
                    raise ValueError(
                        "chunk_number cannot be negative."
                    )

                actual_offset = (
                    offset + (chunk_number * chunk)
                )

            else:

                actual_page_size = page_size
                actual_offset = offset
                chunk_number = 0

            # CACHE KEY
            if search_query:

                cache_key = build_bank_search_cache_key(
                    search_query,
                    property_type_filter,
                    page,
                    page_size,
                    chunk,
                    chunk_number
                )

            else:

                safe_type = (
                    property_type_filter
                    .replace(' ', '_')
                    .replace('/', '_')
                    if property_type_filter
                    else 'all'
                )

                if (
                    page_size > 100
                    and request.GET.get('chunk_number') is not None
                ):

                    cache_key = (
                        f"bank_list_{page}_{page_size}_"
                        f"{chunk}_{chunk_number}_{safe_type}"
                    )

                else:

                    cache_key = (
                        f"bank_list_{page}_{page_size}_{safe_type}"
                    )

            cache_key = versioned_cache_key(
                cache_key,
                "bank_auction_properties"
            )

            # CHECK CACHE
            cached_data = cache_manager.get(cache_key)

            if cached_data:

                try:
                    return Response(
                        json.loads(cached_data),
                        status=status.HTTP_200_OK
                    )

                except (json.JSONDecodeError, TypeError):
                    pass

            # SEARCH USING MEILISEARCH
            if search_query:

                data, total_count = perform_meilisearch_bank_properties(
                    search_query,
                    property_type_filter,
                    actual_offset,
                    actual_page_size
                )

                # DATABASE FALLBACK
                if data is None:

                    data, total_count = perform_db_search_bank_properties(
                        search_query,
                        property_type_filter,
                        actual_offset,
                        actual_page_size
                    )

            else:

                queryset = (
                    BankAuctionProperty.objects
                    .all()
                    .order_by('-bankprop_id')
                    .prefetch_related(
                        'bank_property_highlights',
                        'bank_property_amenities',
                        'bank_pro_doc',
                        'bank_property_images',
                    )
                )

                # PROPERTY TYPE FILTER
                if property_type_filter:

                    queryset = queryset.filter(
                        property_type__icontains=property_type_filter
                    )

                    total_count = queryset.count()

                else:

                    total_count = (
                        get_total_bank_auction_properties_count()
                    )

                # PAGINATION
                objs = queryset[
                    actual_offset:
                    actual_offset + actual_page_size
                ]

                serializer = BankAuctionPropertySerializer(
                    objs,
                    many=True
                )

                data = serializer.data

            # PAGINATION RESPONSE
            total_pages = (
                (total_count + page_size - 1) // page_size
            )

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
                }
            }

            # SAVE CACHE
            try:

                response_json = json.dumps(
                    response_data,
                    default=str
                )

                cache_manager.set(
                    cache_key,
                    response_json,
                    timeout=300
                )

            except Exception:
                pass

            return Response(
                response_data,
                status=status.HTTP_200_OK
            )

        except BankAuctionProperty.DoesNotExist:

            return Response(
                {'error': 'Record not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        except (ValueError, TypeError) as e:

            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )

        except Exception as e:

            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ==========================================================
    # POST API - CREATE PROPERTY + HIGHLIGHTS + AMENITIES + DOCS
    # ==========================================================

    @extend_schema(request=BankAuctionPropertySerializer)
    def post(self, request):

        from rest_framework.exceptions import ValidationError

        try:

            # PARSE HIGHLIGHTS
            highlights = self._parse_collection(
                request.data,
                'bank_property_highlights'
            )

            # PARSE AMENITIES
            amenities = self._parse_collection(
                request.data,
                'bank_property_amenities'
            )

            # VALIDATE HIGHLIGHTS
            self._validate_rows(
                BankAuctionPropertyHighlight,
                highlights,
                'bank_property_highlights'
            )

            # VALIDATE AMENITIES
            self._validate_rows(
                BankAuctionPropertyAmenity,
                amenities,
                'bank_property_amenities'
            )

            payload = request.data.copy()

            payload.pop('new_property_images', None)

            payload['status'] = True

            with transaction.atomic():

                serializer = BankAuctionPropertySerializer(
                    data=payload
                )

                serializer.is_valid(
                    raise_exception=True
                )

                # CREATE PARENT + DOCUMENTS
                bank_obj = serializer.save()

                # SAVE PROPERTY IMAGES
                for image in request.FILES.getlist('new_property_images'):
                    BankAuctionPropertyImages.objects.create(
                        bankpro_id=bank_obj,
                        image=image
                    )

                # CREATE HIGHLIGHTS
                self._apply_child_changes(
                    bank_obj,
                    BankAuctionPropertyHighlight,
                    highlights,
                    [],
                    []
                )

                # CREATE AMENITIES
                self._apply_child_changes(
                    bank_obj,
                    BankAuctionPropertyAmenity,
                    amenities,
                    [],
                    []
                )

            # UPDATE GLOBAL COUNT
            update_total_bank_auction_properties_count(1)

            # INVALIDATE CACHE
            bump_cache_version(
                "bank_auction_properties"
            )

            bank_obj.refresh_from_db()

            return Response(
                {
                    'message': 'Auction property created successfully',
                    'data': BankAuctionPropertySerializer(
                        bank_obj
                    ).data
                },
                status=status.HTTP_201_CREATED
            )

        except (ValueError, ValidationError) as exc:

            return Response(
                {'error': str(exc)},
                status=status.HTTP_400_BAD_REQUEST
            )

        except Exception as e:

            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ==========================================================
    # PUT API - UPDATE PROPERTY + CHILD RECORDS + DOCUMENTS
    # ==========================================================

    @extend_schema(request=BankAuctionPropertySerializer)
    def put(self, request, pk):

        from rest_framework.exceptions import ValidationError

        try:

            # PARSE NEW HIGHLIGHTS
            # Supports the new field name.
            # Also supports the old New_Highlight name for compatibility.
            create_h = self._parse_collection(
                request.data,
                'bank_property_highlights',
                fallback_key='New_Highlight'
            )

            # PARSE UPDATE / DELETE HIGHLIGHTS
            update_h = self._parse_collection(
                request.data,
                'Update_exist_Highlight'
            )

            delete_h = self._parse_collection(
                request.data,
                'Delete_exist_Highlight'
            )

            # PARSE NEW AMENITIES
            # Supports the new field name.
            # Also supports the old New_Amenity name for compatibility.
            create_a = self._parse_collection(
                request.data,
                'bank_property_amenities',
                fallback_key='New_Amenity'
            )

            # PARSE UPDATE / DELETE AMENITIES
            update_a = self._parse_collection(
                request.data,
                'Update_exist_Amenity'
            )

            delete_a = self._parse_collection(
                request.data,
                'Delete_exist_Amenity'
            )

            # VALIDATE HIGHLIGHTS
            self._validate_rows(
                BankAuctionPropertyHighlight,
                create_h,
                'bank_property_highlights'
            )

            self._validate_rows(
                BankAuctionPropertyHighlight,
                update_h,
                'Update_exist_Highlight',
                update=True
            )

            # VALIDATE AMENITIES
            self._validate_rows(
                BankAuctionPropertyAmenity,
                create_a,
                'bank_property_amenities'
            )

            self._validate_rows(
                BankAuctionPropertyAmenity,
                update_a,
                'Update_exist_Amenity',
                update=True
            )

            # PARSE DELETED DOCUMENT IDS
            deleted_doc_ids = self._parse_document_ids(
                request.data
            )

            # PARSE DELETED IMAGE IDS
            deleted_images = request.data.get('deleted_image_ids', '')

            if deleted_images in (None, ''):
                deleted_images = []

            elif isinstance(deleted_images, str):

                if deleted_images.strip().startswith('['):
                    deleted_images = json.loads(deleted_images)
                else:
                    deleted_images = [
                        i.strip()
                        for i in deleted_images.split(',')
                        if i.strip()
                    ]

            if not isinstance(deleted_images, list):
                raise ValueError(
                    'deleted_image_ids must be a list or comma-separated IDs.'
                )

            try:
                deleted_images = [int(i) for i in deleted_images]
            except (TypeError, ValueError):
                raise ValueError('Image IDs must be integers.')

            if any(i <= 0 for i in deleted_images):
                raise ValueError('Image IDs must be positive integers.')

            if len(deleted_images) != len(set(deleted_images)):
                raise ValueError('Duplicate image IDs are not allowed.')
            with transaction.atomic():

                # LOCK PARENT
                bank_obj = (
                    BankAuctionProperty.objects
                    .select_for_update()
                    .get(pk=pk)
                )

                # VALIDATE DOCUMENT OWNERSHIP
                existing_doc_ids = set(
                    BankAuctionPropertyDocs.objects.filter(
                        bankpro_id=bank_obj,
                        doc_id__in=deleted_doc_ids
                    ).values_list(
                        'doc_id',
                        flat=True
                    )
                )


                # VALIDATE IMAGE OWNERSHIP
                existing_image_ids = set(
                    BankAuctionPropertyImages.objects.filter(
                        bankpro_id=bank_obj,
                        id__in=deleted_images
                    ).values_list('id', flat=True)
                )

                if existing_image_ids != set(deleted_images):
                    raise ValueError(
                        'One or more image IDs do not belong '
                        'to this bank auction property.'
                    )

                if existing_doc_ids != set(deleted_doc_ids):

                    raise ValueError(
                        "One or more document IDs do not belong "
                        "to this bank auction property."
                    )

                # PREPARE PARENT UPDATE PAYLOAD
                payload = request.data.copy()

                # Remove child operation fields before serializer validation.
                # These are handled separately below.
                operation_fields = [
                    'bank_property_highlights',
                    'bank_property_amenities',
                    'New_Highlight',
                    'New_Amenity',
                    'Update_exist_Highlight',
                    'Delete_exist_Highlight',
                    'Update_exist_Amenity',
                    'Delete_exist_Amenity',
                    'deleted_doc_ids',
                    'deleted_image_ids',
                    'new_property_images',
                ]

                for field in operation_fields:
                    payload.pop(field, None)

                # UPDATE PARENT + ADD NEW DOCUMENTS
                serializer = BankAuctionPropertySerializer(
                    bank_obj,
                    data=payload,
                    partial=True
                )

                serializer.is_valid(
                    raise_exception=True
                )

                serializer.save()

                # DELETE DOCUMENTS
                if deleted_doc_ids:

                    BankAuctionPropertyDocs.objects.filter(
                        bankpro_id=bank_obj,
                        doc_id__in=deleted_doc_ids
                    ).delete()

                # DELETE SELECTED IMAGES
                if deleted_images:

                    BankAuctionPropertyImages.objects.filter(
                        bankpro_id=bank_obj,
                        id__in=deleted_images
                    ).delete()

                # UPLOAD NEW IMAGES
                for image in request.FILES.getlist('new_property_images'):

                    BankAuctionPropertyImages.objects.create(
                        bankpro_id=bank_obj,
                        image=image
                    )

                # APPLY HIGHLIGHT CHANGES
                self._apply_child_changes(
                    bank_obj,
                    BankAuctionPropertyHighlight,
                    create_h,
                    update_h,
                    delete_h
                )

                # APPLY AMENITY CHANGES
                self._apply_child_changes(
                    bank_obj,
                    BankAuctionPropertyAmenity,
                    create_a,
                    update_a,
                    delete_a
                )

            # INVALIDATE CACHE
            bump_cache_version(
                "bank_auction_properties"
            )

            bank_obj.refresh_from_db()

            return Response(
                {
                    'message': 'Auction property updated successfully',
                    'data': BankAuctionPropertySerializer(
                        bank_obj
                    ).data
                },
                status=status.HTTP_200_OK
            )

        except BankAuctionProperty.DoesNotExist:

            return Response(
                {'error': 'Record not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        except (ValueError, ValidationError) as exc:

            return Response(
                {'error': str(exc)},
                status=status.HTTP_400_BAD_REQUEST
            )

        except Exception as e:

            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ==========================================================
    # DELETE API
    # ==========================================================

    def delete(self, request, pk):

        try:

            with transaction.atomic():

                obj = BankAuctionProperty.objects.select_for_update().get(
                    pk=pk
                )

                obj.delete()

            # UPDATE GLOBAL COUNT
            update_total_bank_auction_properties_count(-1)

            # INVALIDATE CACHE
            bump_cache_version(
                "bank_auction_properties"
            )

            return Response(
                {
                    'message': 'Auction property deleted successfully'
                },
                status=status.HTTP_200_OK
            )

        except BankAuctionProperty.DoesNotExist:

            return Response(
                {'error': 'Record not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        except Exception as e:

            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )



@method_decorator(csrf_exempt, name='dispatch')
class LeasePropertyListAPIView(APIView):
    def get(self, request):
        properties = Property.objects.filter(type__iexact='lease', Admin_status='Approved')
        serializer = PropertySerializer(properties, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)




@method_decorator(csrf_exempt, name='dispatch')
class SellPropertiesByAdminAPIView(APIView):
    """
    Get all properties with type='sell' where user is Admin role
    """
    def get(self, request):
        try:
            properties = Property.objects.filter(
                type__iexact='sell',
                user_id__role='Admin'
            )
            serializer = PropertySerializer(properties, many=True)
            return Response({
                'count': properties.count(),
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class SellPropertiesByNonAdminboxAPIView(APIView):
    """
    Viewport-based spatial filtering.
    
    Query params:
      - south, north, west, east  → bounding box (required for viewport mode)
      - page, page_size            → fallback pagination (default 20)
    
    If bbox params are present → return properties within bounds (no limit).
    If no bbox → return first `page_size` properties (initial load).
    """

    def get(self, request):
        try:
            base_qs = (
                Property.objects
                .filter(type__iexact='sell', Admin_status='Approved')
                .exclude(user_id__role='Admin')
                .exclude(lat__isnull=True)
                .exclude(long__isnull=True)
            )

            south = request.query_params.get('south')
            north = request.query_params.get('north')
            west  = request.query_params.get('west')
            east  = request.query_params.get('east')

            bbox_provided = all([south, north, west, east])

            if bbox_provided:
                # ── Viewport query ──────────────────────────────────────
                try:
                    south, north = float(south), float(north)
                    west,  east  = float(west),  float(east)
                except ValueError:
                    return Response(
                        {'error': 'Invalid bbox params'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                properties = base_qs.filter(
                    lat__gte=south, lat__lte=north,
                    long__gte=west, long__lte=east,
                )

            else:
                # ── Initial load: first 20 only ─────────────────────────
                page_size  = int(request.query_params.get('page_size', 20))
                properties = base_qs.order_by('-boost_date', '-created_at')[:page_size]

            serializer = PropertySerializer(properties, many=True)
            return Response(
                {'count': len(serializer.data), 'data': serializer.data},
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



@method_decorator(csrf_exempt, name='dispatch')
class SellPropertiesByNonAdminCoordinatesAPIView(APIView):
    """
    Get sell properties by non-admin with only coordinates and minimal metadata.
    """
    def get(self, request):
        try:
            properties = Property.objects.filter(
                type__iexact='sell', Admin_status='Approved'
            ).exclude(
                user_id__role='Admin'
            )
            serializer = SellPropertyCoordinatesSerializer(properties, many=True)
            return Response({
                'count': properties.count(),
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@method_decorator(csrf_exempt, name='dispatch')
class SellPropertiesByNonAdminSummaryAPIView(APIView):
    """
    Get sell properties by non-admin with selected summary fields and images.
    """
    def get(self, request, pk):
        try:
            properties = Property.objects.get(pk=pk)
            serializer = SellPropertySummarySerializer(properties)
            return Response({
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class BestDealApprovedPropertiesAPIView(APIView):
    """
    Get all properties with type='best-deal' and Admin_status='Approved'
    """
    def get(self, request):
        try:
            properties = Property.objects.filter(
                type__iexact='best-deal',
                Admin_status='Approved'
            )
            serializer = PropertySerializer(properties, many=True)
            return Response({
                'count': properties.count(),
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


from django.db.models import FloatField,F
from django.db.models.functions import Cast


@method_decorator(csrf_exempt, name='dispatch')
class FilteredPropertyAPIView(APIView):
    """
    Get properties with dynamic filters from payload
    Supports viewport bounds for map optimization
    """

    @extend_schema(
        request=FilteredPropertyRequestSerializer,
        responses={200: FilteredPropertyResponseSerializer},
        description="Get properties using include/exclude filters and optional map viewport bounds."
    )
    def post(self, request):
        try:
            include = request.data.get('include', {})
            exclude = request.data.get('exclude', {})
            
            # Map optimization parameters
            viewport_bounds = request.data.get('viewport_bounds', None)
            limit = request.data.get('limit', None)
            use_map_serializer = request.data.get('for_map', False)

            # Get model fields for type checking
            model_fields = {f.name: f for f in Property._meta.get_fields() if hasattr(f, 'name')}

            def build_kwargs(data_dict):
                kwargs = {}
                for k, v in data_dict.items():
                    if k in model_fields:
                        field = model_fields[k]
                        if isinstance(field, (models.CharField, models.TextField)):
                            kwargs[f"{k}__iexact"] = v
                        else:
                            kwargs[f"{k}__exact"] = v
                    # If field not found, skip or handle error
                return kwargs

            filter_kwargs = build_kwargs(include)
            exclude_kwargs = build_kwargs(exclude)

            # Start with base queryset
            if filter_kwargs and exclude_kwargs:
                properties = Property.objects.filter(**filter_kwargs).exclude(**exclude_kwargs)
            elif filter_kwargs:
                properties = Property.objects.filter(**filter_kwargs)
            elif exclude_kwargs:
                properties = Property.objects.exclude(**exclude_kwargs)
            else:
                properties = Property.objects.all()
            
            # Ensure consistent ordering
            properties = properties.order_by('property_id')

            # Debug logging
            print(f"Filter kwargs: {filter_kwargs}")
            print(f"Exclude kwargs: {exclude_kwargs}")
            print(f"Total properties before limit: {properties.count()}")
            print(f"Limit: {limit}")

            # Apply viewport bounds filtering for map optimization
            if viewport_bounds and all(key in viewport_bounds for key in ['north', 'south', 'east', 'west']):
                try:
                    north = float(viewport_bounds['north'])
                    south = float(viewport_bounds['south'])
                    east = float(viewport_bounds['east'])
                    west = float(viewport_bounds['west'])

                    print('north', north)
                    print('south', south)
                    print('east', east)
                    print('west', west)
                    
                    # Debug logging for viewport bounds
                    print(f"Viewport bounds: North={north}, South={south}, East={east}, West={west}")
                    properties_before_bounds = properties.count()
                    print(f"Properties before bounds filtering: {properties_before_bounds}")
                    
                    # Filter properties within viewport bounds
                    # properties = properties.filter(
                    #     lat__gte=south,
                    #     lat__lte=north,
                    #     long__gte=west,
                    #     long__lte=east
                    # ).order_by('property_id')

                    properties = properties.annotate(
                        lat_float=Cast('lat', FloatField()),
                        long_float=Cast('long', FloatField())
                    ).filter(
                        lat_float__gte=south,
                        lat_float__lte=north,
                        long_float__gte=west,
                        long_float__lte=east
                    )
                    
                    print('properties', properties.first())
                    properties_after_bounds = properties.count()
                    print(f"Properties after bounds filtering: {properties_after_bounds}")
                    
                    # If no properties found in bounds, skip bounds filtering
                    if properties_after_bounds == 0 and properties_before_bounds > 0:
                        print("No properties found in viewport bounds, skipping bounds filtering")
                        # Reset to properties before bounds filtering
                        properties = Property.objects.filter(**filter_kwargs)
                        if exclude_kwargs:
                            properties = properties.exclude(**exclude_kwargs)
                        properties = properties.order_by('property_id')
                        
                except (ValueError, TypeError):
                    # If bounds are invalid, continue without bounds filtering
                    print("Invalid viewport bounds, skipping bounds filtering")
                    pass

            # Apply limit for map optimization
            if limit:
                try:
                    limit = int(limit)
                    print(f"Applying limit: {limit}")
                    properties = properties[:limit]
                    print(f"Properties after limit: {len(properties)}")
                except (ValueError, TypeError):
                    pass

            print(f"Final properties count: {len(properties)}")

            # Choose appropriate serializer
            if use_map_serializer:
                from .serializers import PropertyMapSerializer
                serializer = PropertyMapSerializer(properties, many=True)
            else:
                serializer = PropertySerializer(properties, many=True)

            return Response({
                # 'count': properties.count() if not limit else min(properties.count(), int(limit) if isinstance(limit, int) else 0),
                'count': len(properties) if limit else properties.count(),
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# @method_decorator(csrf_exempt, name='dispatch')
# class FilteredPropertyAPIView(APIView):
#     """
#     Get properties with dynamic filters from payload
#     Supports viewport-based fetching with city clustering and 20-record limit
#     """
#     def post(self, request):
#         try:
#             include = request.data.get('include', {})
#             exclude = request.data.get('exclude', {})
#             viewport_bounds = request.data.get('viewport_bounds', {})
#             zoom = request.data.get('zoom', 5)

#             # Get model fields for type checking
#             model_fields = {f.name: f for f in Property._meta.get_fields() if hasattr(f, 'name')}

#             def build_kwargs(data_dict):
#                 kwargs = {}
#                 for k, v in data_dict.items():
#                     if k in model_fields:
#                         field = model_fields[k]
#                         if isinstance(field, (models.CharField, models.TextField)):
#                             kwargs[f"{k}__iexact"] = v
#                         else:
#                             kwargs[f"{k}__exact"] = v
#                     # If field not found, skip or handle error
#                 return kwargs

#             filter_kwargs = build_kwargs(include)
#             exclude_kwargs = build_kwargs(exclude)

#             # Start with base queryset
#             if filter_kwargs and exclude_kwargs:
#                 properties = Property.objects.filter(**filter_kwargs).exclude(**exclude_kwargs)
#             elif filter_kwargs:
#                 properties = Property.objects.filter(**filter_kwargs)
#             elif exclude_kwargs:
#                 properties = Property.objects.exclude(**exclude_kwargs)
#             else:
#                 properties = Property.objects.all()

#             # Filter out properties without coordinates
#             properties = properties.exclude(lat__isnull=True).exclude(long__isnull=True)
#             properties = properties.exclude(lat='').exclude(long='')

#             # Determine zoom level and fetch accordingly
#             zoom_level = int(zoom) if zoom else 5
            
#             if zoom_level <= 8:
#                 # City-level clustering for zoomed out views
#                 return self.get_city_level_properties(properties, request)
#             else:
#                 # Individual properties with 20-record limit for zoomed in views
#                 return self.get_individual_properties(properties, viewport_bounds, request)

#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     def get_city_level_properties(self, properties, request):
#         """
#         Return city-level property clustering for zoomed out views
#         """
#         try:
#             # Apply viewport bounds if provided
#             viewport_bounds = request.data.get('viewport_bounds', {})
#             if viewport_bounds and all(key in viewport_bounds for key in ['north', 'south', 'east', 'west']):
#                 try:
#                     north = float(viewport_bounds['north'])
#                     south = float(viewport_bounds['south'])
#                     east = float(viewport_bounds['east'])
#                     west = float(viewport_bounds['west'])
                    
#                     properties = properties.annotate(
#                         lat_float=Cast('lat', FloatField()),
#                         long_float=Cast('long', FloatField())
#                     ).filter(
#                         lat_float__gte=south,
#                         lat_float__lte=north,
#                         long_float__gte=west,
#                         long_float__lte=east
#                     )
#                 except (ValueError, TypeError):
#                     pass

#             # Group by city and calculate aggregates
#             from django.db.models import Count, Avg, Min, Max, Q
            
#             city_data = []
            
#             # Extract city name from location field
#             for prop in properties:
#                 location = prop.location or ''
#                 if ',' in location:
#                     city_name = location.split(',')[0].strip()
#                 else:
#                     city_name = location.strip() or 'Unknown'
                
#                 # Find existing city entry or create new one
#                 existing_city = next((city for city in city_data if city['city_name'] == city_name), None)
                
#                 if existing_city:
#                     # Update aggregates
#                     existing_city['property_count'] += 1
#                     existing_city['properties'].append(prop)
#                     if prop.price:
#                         existing_city['total_price'] += prop.price
#                         existing_city['min_price'] = min(existing_city['min_price'], prop.price)
#                         existing_city['max_price'] = max(existing_city['max_price'], prop.price)
#                     existing_city['total_lat'] += float(prop.lat) if prop.lat else 0
#                     existing_city['total_lng'] += float(prop.long) if prop.long else 0
#                 else:
#                     # Create new city entry
#                     city_data.append({
#                         'city_name': city_name,
#                         'property_count': 1,
#                         'properties': [prop],
#                         'total_price': prop.price or 0,
#                         'min_price': prop.price or 0,
#                         'max_price': prop.price or 0,
#                         'total_lat': float(prop.lat) if prop.lat else 0,
#                         'total_lng': float(prop.long) if prop.long else 0
#                     })
            
#             # Transform city data to frontend format
#             transformed_cities = []
#             for city in city_data:
#                 if city['property_count'] > 0:
#                     avg_price = city['total_price'] / city['property_count'] if city['property_count'] > 0 else 0
#                     center_lat = city['total_lat'] / city['property_count']
#                     center_lng = city['total_lng'] / city['property_count']
                    
#                     transformed_cities.append({
#                         'id': f"city_{city['city_name'].replace(' ', '_').lower()}",
#                         'lat': center_lat,
#                         'lng': center_lng,
#                         'type': 'city_cluster',
#                         'price': round(avg_price),
#                         'area': 0,
#                         'city': city['city_name'],
#                         'locality': city['city_name'],
#                         'title': f"{city['property_count']} properties in {city['city_name']}",
#                         'bhk': 0,
#                         'status': 'city_cluster',
#                         'property_count': city['property_count'],
#                         'min_price': city['min_price'],
#                         'max_price': city['max_price'],
#                         'created_at': timezone.now().isoformat()
#                     })
            
#             # Sort by property count
#             transformed_cities.sort(key=lambda x: x['property_count'], reverse=True)
            
#             return Response({
#                 'success': True,
#                 'count': len(transformed_cities),
#                 'properties': transformed_cities,
#                 'zoom': int(request.data.get('zoom', 5)),
#                 'isCityLevel': True
#             }, status=status.HTTP_200_OK)
            
#         except Exception as e:
#             return Response({'error': f'City clustering error: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     def get_individual_properties(self, properties, viewport_bounds, request):
#         """
#         Return individual properties with 20-record limit for zoomed in views
#         """
#         try:
#             # Apply viewport bounds if provided
#             if viewport_bounds and all(key in viewport_bounds for key in ['north', 'south', 'east', 'west']):
#                 try:
#                     north = float(viewport_bounds['north'])
#                     south = float(viewport_bounds['south'])
#                     east = float(viewport_bounds['east'])
#                     west = float(viewport_bounds['west'])
                    
#                     properties = properties.annotate(
#                         lat_float=Cast('lat', FloatField()),
#                         long_float=Cast('long', FloatField())
#                     ).filter(
#                         lat_float__gte=south,
#                         lat_float__lte=north,
#                         long_float__gte=west,
#                         long_float__lte=east
#                     )
#                 except (ValueError, TypeError):
#                     pass

#             # Order by creation date and limit to 20 records
#             properties = properties.order_by('-created_at')[:20]
            
#             # Transform to frontend format
#             transformed_properties = []
#             for prop in properties:
#                 transformed_properties.append({
#                     'id': prop.property_id,
#                     'lat': float(prop.lat) if prop.lat else 0,
#                     'lng': float(prop.long) if prop.long else 0,
#                     'type': prop.property_type or 'apartment',
#                     'price': prop.price or 0,
#                     'area': prop.buildup_area or 1000,
#                     'city': prop.location.split(',')[0] if prop.location and ',' in prop.location else (prop.location or 'India'),
#                     'locality': prop.nearby or (prop.location.split(',')[0] if prop.location and ',' in prop.location else prop.location or 'Location'),
#                     'title': prop.property_name or f"{prop.property_type or 'Property'} in {prop.nearby or 'City'}",
#                     'bhk': prop.bedrooms_count or 2,
#                     'status': 'ready',
#                     'created_at': prop.created_at.isoformat() if prop.created_at else timezone.now().isoformat()
#                 })
            
#             return Response({
#                 'success': True,
#                 'count': len(transformed_properties),
#                 'properties': transformed_properties,
#                 'zoom': int(request.data.get('zoom', 5)),
#                 'isCityLevel': False
#             }, status=status.HTTP_200_OK)
            
#         except Exception as e:
#             return Response({'error': f'Individual properties error: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class FilteredListPropertyAPIView(APIView):
    """
    Get properties with dynamic filters from payload
    Supports offset and limit for infinite scrolling with caching
    """
    def post(self, request):
        try:
            include = request.data.get('include', {})
            exclude = request.data.get('exclude', {})
            offset = request.data.get('offset', 0)
            limit = request.data.get('limit', 10)

            # Convert offset and limit to integers
            try:
                offset = int(offset)
                limit = int(limit)
            except (ValueError, TypeError):
                offset = 0
                limit = 10

            # Create cache key based on filters and pagination
            # Sanitize filter parameters for cache key
            def sanitize_for_cache(data_dict):
                sanitized = {}
                for k, v in data_dict.items():
                    if v is not None:
                        # Replace spaces and special characters with underscores
                        safe_key = k.replace(' ', '_').replace('/', '_').replace('%', '_')
                        safe_value = str(v).replace(' ', '_').replace('/', '_').replace('%', '_')
                        sanitized[safe_key] = safe_value
                return sanitized

            safe_include = sanitize_for_cache(include)
            safe_exclude = sanitize_for_cache(exclude)
            print('safe_include', safe_include)
            print('safe_exclude', safe_exclude)
            # Build cache key
            include_str = '_'.join([f"{k}_{v}" for k, v in sorted(safe_include.items())])
            exclude_str = '_'.join([f"{k}_{v}" for k, v in sorted(safe_exclude.items())])
            cache_key = f"properties_list_{offset}_{limit}_{include_str}_{exclude_str}"
            cache_key = versioned_cache_key(cache_key, "properties")
            
            # Try to get from cache first using cache manager
            cached_data = cache_manager.get(cache_key)
            if cached_data:
                try:
                    return Response(json.loads(cached_data), status=status.HTTP_200_OK)
                except (json.JSONDecodeError, TypeError):
                    pass  # Invalid cache data, continue with database query

            # Get model fields for type checking
            model_fields = {f.name: f for f in Property._meta.get_fields() if hasattr(f, 'name')}

            def build_kwargs(data_dict):
                kwargs = {}
                for k, v in data_dict.items():
                    # Handle Django lookup expressions (like price__gte, price__lte)
                    if '__' in k:
                        field_name = k.split('__')[0]
                        lookup_expr = '__' + '__'.join(k.split('__')[1:])
                        
                        if field_name in model_fields:
                            field = model_fields[field_name]
                            # For text fields, use iexact for exact matches, but preserve other lookups
                            if lookup_expr == '__exact' and isinstance(field, (models.CharField, models.TextField)):
                                kwargs[f"{field_name}__iexact"] = v
                            else:
                                kwargs[k] = v  # Keep the original lookup expression
                        else:
                            kwargs[k] = v  # Keep the original if field not found
                    else:
                        # Handle regular field names
                        if k in model_fields:
                            field = model_fields[k]
                            if isinstance(field, (models.CharField, models.TextField)):
                                kwargs[f"{k}__iexact"] = v
                            else:
                                kwargs[f"{k}__exact"] = v
                        # If field not found, skip or handle error
                return kwargs

            filter_kwargs = build_kwargs(include)
            exclude_kwargs = build_kwargs(exclude)

            # Start with base queryset
            if filter_kwargs and exclude_kwargs:
                properties = Property.objects.filter(**filter_kwargs).exclude(**exclude_kwargs)
            elif filter_kwargs:
                properties = Property.objects.filter(**filter_kwargs)
            elif exclude_kwargs:
                properties = Property.objects.exclude(**exclude_kwargs)
            else:
                properties = Property.objects.all()
            
            # Get total count before pagination
            total_count = properties.count()
            
            # Apply pagination
            properties = properties[offset:offset + limit]

            serializer = PropertyMapSerializer(properties, many=True)

            response_data = {
                'count': total_count,
                'offset': offset,
                'limit': limit,
                'has_more': offset + limit < total_count,
                'data': serializer.data
            }

            # Try to cache the result using cache manager
            try:
                response_json = json.dumps(response_data, default=str)
                cache_manager.set(cache_key, response_json, timeout=300)  # Cache for 5 minutes
            except Exception:
                pass  # Cache not available, continue

            return Response(response_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class FilteredBankAuctionPropertyAPIView(APIView):
    """
    Get properties with dynamic filters from payload
    """
    def post(self, request):
        try:
            include = request.data.get('include', {})
            exclude = request.data.get('exclude', {})

            # Get model fields for type checking
            model_fields = {f.name: f for f in BankAuctionProperty._meta.get_fields() if hasattr(f, 'name')}

            def build_kwargs(data_dict):
                kwargs = {}
                for k, v in data_dict.items():
                    if k in model_fields:
                        field = model_fields[k]
                        if isinstance(field, (models.CharField, models.TextField)):
                            kwargs[f"{k}__iexact"] = v
                        else:
                            kwargs[f"{k}__exact"] = v
                    # If field not found, skip or handle error
                return kwargs

            filter_kwargs = build_kwargs(include)
            exclude_kwargs = build_kwargs(exclude)

            if filter_kwargs and exclude_kwargs:
                properties = BankAuctionProperty.objects.filter(**filter_kwargs).exclude(**exclude_kwargs)
            elif filter_kwargs:
                properties = BankAuctionProperty.objects.filter(**filter_kwargs)
            elif exclude_kwargs:
                properties = BankAuctionProperty.objects.exclude(**exclude_kwargs)
            else:
                properties = BankAuctionProperty.objects.all()

            serializer = BankAuctionPropertySerializer(properties, many=True)

            return Response({
                'count': properties.count(),
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




@method_decorator(csrf_exempt, name='dispatch')
class SellPropertiesByNonAdminAPIView(APIView):
    """
    Get all properties with type='sell' where user is NOT Admin role
    """
    def get(self, request):
        try:
            properties = Property.objects.filter(
                type__iexact='sell', Admin_status='Approved'
            ).exclude(
                user_id__role='Admin'
            )[:10]
            serializer = SellPropertySummarySerializer(properties, many=True)
            return Response({
                'count': properties.count(),
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)





@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyAPIView_old(APIView):

    def get(self, request, pk=None):

        try:

            if pk:

                property_obj = (
                    AdProperty.objects
                    .select_related(
                        "user_id",
                        "category_id"
                    )
                    .prefetch_related(
                        "AdProperty_images"
                    )
                    .get(pk=pk)
                )

                serializer = AdPropertySerializer(
                    property_obj
                )

                return Response(
                    serializer.data,
                    status=status.HTTP_200_OK
                )

            queryset = (
                AdProperty.objects
                .select_related(
                    "user_id",
                    "category_id"
                )
                .prefetch_related(
                    "AdProperty_images"
                )
                .order_by("-property_id")
            )

            serializer = AdPropertySerializer(
                queryset,
                many=True
            )

            return Response(
                serializer.data,
                status=status.HTTP_200_OK
            )

        except AdProperty.DoesNotExist:
            return Response(
                {"error": "Property not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @extend_schema(request=AdPropertySerializer)
    def post(self, request):

        try:

            payload = request.data.get("properties")

            # -------------------------
            # SINGLE RECORD
            # -------------------------
            if not payload:

                data = request.data.copy()
                data["status"] = True

                serializer = AdPropertySerializer(data=data)

                if serializer.is_valid():

                    property_obj = serializer.save()

                    response_serializer = AdPropertySerializer(
                        property_obj
                    )

                    return Response(
                        {
                            "message": "Property created successfully",
                            "data": response_serializer.data
                        },
                        status=status.HTTP_201_CREATED
                    )

                return Response(
                    serializer.errors,
                    status=status.HTTP_400_BAD_REQUEST
                )

            # -------------------------
            # MULTIPLE RECORDS
            # -------------------------
            if isinstance(payload, str):
                properties = json.loads(payload)
            else:
                properties = payload

            created_data = []
            errors = []

            for index, property_data in enumerate(properties):

                property_data["status"] = True

                serializer = AdPropertySerializer(
                    data=property_data
                )

                if not serializer.is_valid():

                    errors.append(
                        {
                            "index": index,
                            "errors": serializer.errors
                        }
                    )
                    continue

                property_obj = serializer.save()

                images = request.FILES.getlist(
                    f"property_{index}_images"
                )

                if images:

                    AdProperty_images.objects.bulk_create(
                        [
                            AdProperty_images(
                                property=property_obj,
                                image=image
                            )
                            for image in images
                        ]
                    )

                created_data.append(
                    AdPropertySerializer(
                        property_obj
                    ).data
                )

            return Response(
                {
                    "message": "Properties processed",
                    "created_count": len(created_data),
                    "error_count": len(errors),
                    "data": created_data,
                    "errors": errors
                },
                status=status.HTTP_201_CREATED
            )

        except Exception as e:

            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @extend_schema(request=AdPropertySerializer)
    def put(self, request, pk):

        try:

            property_obj = (
                AdProperty.objects
                .prefetch_related(
                    "AdProperty_images"
                )
                .get(pk=pk)
            )

        except AdProperty.DoesNotExist:

            return Response(
                {"error": "Property not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        try:

            deleted_ids = request.data.get(
                "deleted_image_ids",
                []
            )

            if isinstance(
                deleted_ids,
                str
            ):
                deleted_ids = [
                    int(x.strip())
                    for x in deleted_ids.split(",")
                    if x.strip().isdigit()
                ]

            elif not isinstance(
                deleted_ids,
                list
            ):
                deleted_ids = []

            for img_id in deleted_ids:

                try:

                    image = (
                        AdProperty_images.objects
                        .get(
                            id=img_id,
                            property=property_obj
                        )
                    )

                    if (
                        image.image
                        and
                        os.path.exists(
                            image.image.path
                        )
                    ):
                        os.remove(
                            image.image.path
                        )

                    image.delete()

                except AdProperty_images.DoesNotExist:
                    pass

            serializer = AdPropertySerializer(
                property_obj,
                data=request.data,
                partial=True
            )

            if serializer.is_valid():

                property_obj = serializer.save()

                response_serializer = (
                    AdPropertySerializer(
                        property_obj
                    )
                )

                return Response(
                    {
                        "message":
                        "Property updated successfully",
                        "data":
                        response_serializer.data
                    },
                    status=status.HTTP_200_OK
                )

            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST
            )

        except Exception as e:

            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def delete(self, request, pk):

        try:

            property_obj = (
                AdProperty.objects
                .prefetch_related(
                    "AdProperty_images"
                )
                .get(pk=pk)
            )

            for image in (
                property_obj
                .AdProperty_images
                .all()
            ):

                try:

                    if (
                        image.image
                        and
                        os.path.exists(
                            image.image.path
                        )
                    ):
                        os.remove(
                            image.image.path
                        )

                except Exception:
                    pass

            property_obj.delete()

            return Response(
                {
                    "message":
                    "Property deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdProperty.DoesNotExist:

            return Response(
                {"error": "Property not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        except Exception as e:

            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )




import json

from django.db import transaction
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.parsers import (
    MultiPartParser,
    FormParser,
    JSONParser,
)

from drf_spectacular.utils import extend_schema

from .models import (
    AdProperty,
    AdProperty_images,
    AdPropertyBuilderDetails,
    AdPropertyConfiguration,
    AdPropertyFloorPlanImage,
    AdPropertyLocationAdvantage,
    AdPropertyHighlight,
    AdPropertyAmenity,
    AdPropertySpecification,
    AdPropertyBrochure,
)

from .serializers import (
    AdPropertySerializer,
    AdPropertyRequestSerializer,

    AdProperty_imagesSerializer,
    AdProperty_imagesUploadSerializer,

    AdPropertyBuilderDetailsSerializer,
    AdPropertyBuilderDetailsRequestSerializer,

    AdPropertyConfigurationSerializer,
    AdPropertyConfigurationRequestSerializer,

    AdPropertyFloorPlanImageSerializer,
    AdPropertyFloorPlanRequestSerializer,

    AdPropertyLocationAdvantageSerializer,
    AdPropertyLocationAdvantageRequestSerializer,

    AdPropertyHighlightSerializer,
    AdPropertyHighlightRequestSerializer,

    AdPropertyAmenitySerializer,
    AdPropertyAmenityRequestSerializer,

    AdPropertySpecificationSerializer,
    AdPropertySpecificationRequestSerializer,

    AdPropertyBrochureSerializer,
    AdPropertyBrochureRequestSerializer,

    AdPropertyCombinedRequestSerializer,
    AdPropertyCombinedUpdateRequestSerializer,
)



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyAPIView(APIView):

    parser_classes = [
        MultiPartParser,
        FormParser,
        JSONParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertySerializer
    )
    def get(self, request, pk=None):

        try:

            queryset = (
                AdProperty.objects
                .select_related(
                    "user_id",
                    "category_id"
                )
                .prefetch_related(
                    "hero_images",
                    "configurations__floor_plan_images",
                    "location_advantages",
                    "property_highlights",
                    "property_amenities",
                    "specifications",
                    "brochures",
                )
            )

            if pk:

                property_obj = queryset.get(
                    property_id=pk
                )

                serializer = AdPropertySerializer(
                    property_obj,
                    context={"request": request}
                )

                return Response(
                    {
                        "success": True,
                        "data": serializer.data
                    },
                    status=status.HTTP_200_OK
                )

            queryset = queryset.order_by(
                "-property_id"
            )

            serializer = AdPropertySerializer(
                queryset,
                many=True,
                context={"request": request}
            )

            return Response(
                {
                    "success": True,
                    "count": queryset.count(),
                    "data": serializer.data
                },
                status=status.HTTP_200_OK
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        except Exception as e:

            return Response(
                {
                    "success": False,
                    "message": str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyRequestSerializer,
        responses=AdPropertySerializer
    )
    def post(self, request):

        try:

            data = request.data.copy()

            data["status"] = True

            serializer = AdPropertyRequestSerializer(
                data=data
            )

            if not serializer.is_valid():

                return Response(
                    {
                        "success": False,
                        "errors": serializer.errors
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            property_obj = serializer.save()

            response_serializer = AdPropertySerializer(
                property_obj,
                context={"request": request}
            )

            return Response(
                {
                    "success": True,
                    "message": "Property created successfully",
                    "data": response_serializer.data
                },
                status=status.HTTP_201_CREATED
            )

        except Exception as e:

            return Response(
                {
                    "success": False,
                    "message": str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ============================================================
    # PUT
    # ============================================================

    @extend_schema(
        request=AdPropertyRequestSerializer,
        responses=AdPropertySerializer
    )
    def put(self, request, pk):

        try:

            property_obj = AdProperty.objects.get(
                property_id=pk
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        try:

            serializer = AdPropertyRequestSerializer(
                property_obj,
                data=request.data,
                partial=True
            )

            if not serializer.is_valid():

                return Response(
                    {
                        "success": False,
                        "errors": serializer.errors
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            property_obj = serializer.save()

            response_serializer = AdPropertySerializer(
                property_obj,
                context={"request": request}
            )

            return Response(
                {
                    "success": True,
                    "message": "Property updated successfully",
                    "data": response_serializer.data
                },
                status=status.HTTP_200_OK
            )

        except Exception as e:

            return Response(
                {
                    "success": False,
                    "message": str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ============================================================
    # DELETE
    # ============================================================

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            property_obj = AdProperty.objects.get(
                property_id=pk
            )

            property_obj.delete()

            return Response(
                {
                    "success": True,
                    "message": "Property deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        except Exception as e:

            return Response(
                {
                    "success": False,
                    "message": str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


# @method_decorator(csrf_exempt, name="dispatch")
# class AdPropertyPerformanceAPIView_old(APIView):
#     """Paginated AdProperty listing with filters, search, caching, and children."""

#     @extend_schema(
#         responses=AdPropertySerializer(many=True)
#     )
#     def get(self, request):
#         try:
#             page = max(int(request.query_params.get("page", 1)), 1)
#             page_size = int(request.query_params.get("page_size", 20))
#             chunk = max(int(request.query_params.get("chunk", 100)), 1)
#             chunk_number = request.query_params.get("chunk_number")

#             allowed_page_sizes = [10, 20, 30, 40, 50, 100, 500, 1000, 5000]
#             if page_size not in allowed_page_sizes:
#                 page_size = 20

#             offset = (page - 1) * page_size
#             if page_size > 100 and chunk_number is not None:
#                 chunk_number = max(int(chunk_number), 0)
#                 actual_offset = offset + (chunk_number * chunk)
#                 actual_page_size = chunk
#             else:
#                 chunk_number = 0
#                 actual_offset = offset
#                 actual_page_size = page_size

#             search_query = (
#                 request.query_params.get("search_query")
#                 or request.query_params.get("search")
#                 or ""
#             ).strip()
#             property_type = request.query_params.get("property_type", "").strip()
#             property_type_mode = request.query_params.get("type", "").strip()
#             category_name = request.query_params.get("category_name", "").strip()
#             city = request.query_params.get("city", "").strip()
#             location = request.query_params.get("location", "").strip()
#             posted_by = request.query_params.get("posted_by", "").strip()
#             admin_status = request.query_params.get("Admin_status", "").strip()
#             user_id = request.query_params.get("user_id", "").strip()
#             displaying_pannels = request.query_params.get(
#                 "displaying_pannels", ""
#             ).strip()
#             priority = request.query_params.get("priority", "").strip()
#             status_filter = request.query_params.get("status", "").strip()
#             if status_filter.lower() not in ("", "true", "false"):
#                 raise ValueError("status must be true or false")

#             cache_key = versioned_cache_key(
#                 build_ad_property_cache_key(
#                     search_query,
#                     property_type,
#                     property_type_mode,
#                     location,
#                     displaying_pannels,
#                     priority,
#                     admin_status,
#                     status_filter,
#                     page,
#                     page_size,
#                     chunk,
#                     chunk_number,
#                 ),
#                 "ad_properties",
#             )
#             cached_data = cache_manager.get(cache_key)
#             if cached_data:
#                 try:
#                     return Response(json.loads(cached_data), status=status.HTTP_200_OK)
#                 except (json.JSONDecodeError, TypeError):
#                     pass

#             properties, total_count = perform_meilisearch_ad_properties(
#                 search_query,
#                 property_type,
#                 property_type_mode,
#                 location,
#                 displaying_pannels,
#                 priority,
#                 admin_status or "All",
#                 status_filter,
#                 actual_offset,
#                 actual_page_size,
#             )
#             if properties is None:
#                 properties, total_count = perform_db_search_ad_properties(
#                     search_query,
#                     property_type,
#                     property_type_mode,
#                     location,
#                     displaying_pannels,
#                     priority,
#                     admin_status or "All",
#                     status_filter,
#                     actual_offset,
#                     actual_page_size,
#                     category_name,
#                     city,
#                     posted_by,
#                     user_id,
#                 )

#             serializer = AdPropertySerializer(
#                 properties, many=True, context={"request": request}
#             )

#             total_pages = (total_count + page_size - 1) // page_size
#             response_data = {
#                 "success": True,
#                 "data": serializer.data,
#                 "pagination": {
#                     "current_page": page,
#                     "page_size": page_size,
#                     "chunk": chunk if page_size > 100 else None,
#                     "chunk_number": chunk_number if page_size > 100 else None,
#                     "returned_count": len(serializer.data),
#                     "total_count": total_count,
#                     "total_pages": total_pages,
#                     "has_next": page < total_pages,
#                     "has_previous": page > 1,
#                     "next_page": page + 1 if page < total_pages else None,
#                     "previous_page": page - 1 if page > 1 else None,
#                 },
#             }

#             cache_manager.set(
#                 cache_key,
#                 json.dumps(response_data, default=str),
#                 timeout=300,
#             )
#             return Response(response_data, status=status.HTTP_200_OK)

#         except (ValueError, TypeError):
#             return Response(
#                 {"success": False, "message": "Invalid pagination or filter parameter"},
#                 status=status.HTTP_400_BAD_REQUEST,
#             )
#         except Exception as exc:
#             return Response(
#                 {"success": False, "message": str(exc)},
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             )




EARTH_RADIUS_KM = 6371.0
NO_COORD_DISTANCE = 99999.0

# Numeric values stored in your CharField lat/long columns.
COORDINATE_REGEX = r"^-?[0-9]+(\.[0-9]+)?$"


def parse_property_nearby_location(request):
    """
    Read and validate the user's coordinates.

    Supported:
        ?lat=17.3616&long=78.4747
        ?lat=17.3616&lng=78.4747

    Returns None when no coordinates are supplied.
    """

    user_lat = request.query_params.get("lat")
    user_lng = (
        request.query_params.get("lng")
        or request.query_params.get("long")
    )

    if not user_lat and not user_lng:
        return None

    if not user_lat or not user_lng:
        raise ValueError(
            "Both lat and long/lng are required for nearby search."
        )

    try:
        user_lat = float(user_lat)
        user_lng = float(user_lng)

    except (ValueError, TypeError):
        raise ValueError(
            "Invalid latitude or longitude."
        )

    if not math.isfinite(user_lat) or not math.isfinite(user_lng):
        raise ValueError(
            "Latitude and longitude must be valid numbers."
        )

    if not -90 <= user_lat <= 90:
        raise ValueError(
            "Latitude must be between -90 and 90."
        )

    if not -180 <= user_lng <= 180:
        raise ValueError(
            "Longitude must be between -180 and 180."
        )

    return {
        "lat": round(user_lat, 3),
        "lng": round(user_lng, 3),
    }


def build_property_distance_expression(user_lat, user_lng):
    """
    Calculate the Haversine distance in kilometres.

    AdProperty.lat and AdProperty.long are CharFields,
    so their values are converted to numeric values first.
    """

    latitude = Radians(F("_nearby_lat"))
    user_latitude = Radians(
        Value(user_lat, output_field=FloatField())
    )

    delta_latitude = Radians(
        F("_nearby_lat") -
        Value(user_lat, output_field=FloatField())
    )

    delta_longitude = Radians(
        F("_nearby_lng") -
        Value(user_lng, output_field=FloatField())
    )

    a_expression = (
        Power(
            Sin(delta_latitude / Value(2.0)),
            Value(2.0),
        )
        +
        Cos(latitude)
        *
        Cos(user_latitude)
        *
        Power(
            Sin(delta_longitude / Value(2.0)),
            Value(2.0),
        )
    )

    # Protect ASin(Sqrt(a)) against floating-point rounding.
    safe_a_expression = Least(
        Greatest(
            a_expression,
            Value(0.0),
        ),
        Value(1.0),
    )

    distance_expression = (
        Value(2.0)
        *
        Value(EARTH_RADIUS_KM)
        *
        ASin(
            Sqrt(safe_a_expression)
        )
    )

    return Case(
        When(
            _nearby_lat__isnull=False,
            _nearby_lng__isnull=False,
            _nearby_lat__gte=-90,
            _nearby_lat__lte=90,
            _nearby_lng__gte=-180,
            _nearby_lng__lte=180,
            then=Round(
                distance_expression,
                precision=5,
            ),
        ),
        default=Value(
            NO_COORD_DISTANCE,
            output_field=FloatField(),
        ),
        output_field=FloatField(),
    )


def build_nearby_cache_suffix(
    nearby,
    category_name="",
    city="",
    posted_by="",
):
    """
    Make nearby cache keys unique for coordinates and
    filters that are not included in the existing cache key.
    """

    cache_data = {
        "lat": nearby["lat"],
        "lng": nearby["lng"],
        "category_name": category_name,
        "city": city,
        "posted_by": posted_by,
    }

    cache_string = json.dumps(
        cache_data,
        sort_keys=True,
    )

    return hashlib.md5(
        cache_string.encode("utf-8")
    ).hexdigest()


def perform_nearby_ad_property_search(
    user_lat,
    user_lng,
    search_query="",
    property_type="",
    property_type_mode="",
    location="",
    displaying_pannels="",
    priority="",
    admin_status="All",
    status_filter="",
    category_name="",
    city="",
    posted_by="",
    user_id=None,
    actual_offset=0,
    actual_page_size=20,
):
    """
    Nearby search using the database.

    Applies the supplied filters, calculates distance,
    and orders properties nearest-first.
    """

    queryset = AdProperty.objects.all()

    # ============================================================
    # PROPERTY TYPE
    # ============================================================

    if property_type:
        queryset = queryset.filter(
            property_type__iexact=property_type
        )

    # ============================================================
    # TYPE
    # ============================================================

    if property_type_mode:
        queryset = queryset.filter(
            type__iexact=property_type_mode
        )

    # ============================================================
    # LOCATION
    # ============================================================

    if location:
        queryset = queryset.filter(
            location__icontains=location
        )

    # ============================================================
    # CITY
    # ============================================================

    if city:
        queryset = queryset.filter(
            city__icontains=city
        )

    # ============================================================
    # CATEGORY
    # ============================================================

    if category_name:
        queryset = queryset.filter(
            category_id__category__icontains=category_name
        )

    # ============================================================
    # POSTED BY
    # ============================================================

    if posted_by:
        queryset = queryset.filter(
            posted_by__iexact=posted_by
        )

    # ============================================================
    # DISPLAYING PANELS
    # ============================================================

    if displaying_pannels:
        queryset = queryset.filter(
            displaying_pannels__contains=[
                displaying_pannels
            ]
        )

    # ============================================================
    # PRIORITY
    # ============================================================

    if priority:
        queryset = queryset.filter(
            priority__iexact=priority
        )

    # ============================================================
    # ADMIN STATUS
    # ============================================================

    if admin_status and admin_status.lower() != "all":
        queryset = queryset.filter(
            Admin_status__iexact=admin_status
        )

    # ============================================================
    # STATUS
    # ============================================================

    if status_filter:
        status_value = (
            status_filter.lower() == "true"
        )

        queryset = queryset.filter(
            status=status_value
        )

    # ============================================================
    # USER ID
    # ============================================================

    if user_id:
        queryset = queryset.filter(
            user_id_id=user_id
        )

    # ============================================================
    # SEARCH
    # ============================================================


    if search_query:
        queryset = queryset.filter(
            Q(builder_details__builder_name__icontains=search_query)
            | Q(configurations__bhk_type__icontains=search_query)
            | Q(address__icontains=search_query)
            | Q(city__icontains=search_query)
            | Q(location__icontains=search_query)
            | Q(landmark__icontains=search_query)
            | Q(property_name__icontains=search_query)
            | Q(property_type__icontains=search_query)
            | Q(facing__icontains=search_query)
            | Q(posted_by__icontains=search_query)
            | Q(category_id__category__icontains=search_query)
        ).distinct()

    
    # if search_query:
    #     queryset = queryset.filter(
    #         Q(property_name__icontains=search_query)
    #         | Q(location__icontains=search_query)
    #         | Q(city__icontains=search_query)
    #         | Q(property_type__icontains=search_query)
    #         | Q(facing__icontains=search_query)
    #         | Q(posted_by__icontains=search_query)
    #         | Q(category_id__category__icontains=search_query)
    #     )

    # ============================================================
    # CONVERT CHARFIELD COORDINATES TO FLOAT
    # ============================================================

    queryset = queryset.annotate(

        _nearby_lat=Case(
            When(
                lat__regex=COORDINATE_REGEX,
                then=Cast(
                    Trim(F("lat")),
                    FloatField(),
                ),
            ),
            default=Value(
                None,
                output_field=FloatField(),
            ),
            output_field=FloatField(),
        ),

        _nearby_lng=Case(
            When(
                long__regex=COORDINATE_REGEX,
                then=Cast(
                    Trim(F("long")),
                    FloatField(),
                ),
            ),
            default=Value(
                None,
                output_field=FloatField(),
            ),
            output_field=FloatField(),
        ),
    )

    # ============================================================
    # CALCULATE DISTANCE
    # ============================================================

    queryset = queryset.annotate(
        distance_km=build_property_distance_expression(
            user_lat,
            user_lng,
        )
    )

    # ============================================================
    # NEAREST PROPERTY FIRST
    # ============================================================

    queryset = queryset.order_by(
        "distance_km",
        "property_id",
    )

    # ============================================================
    # TOTAL COUNT
    # ============================================================

    total_count = queryset.count()

    # ============================================================
    # PAGINATION
    # ============================================================

    properties = queryset[
        actual_offset:
        actual_offset + actual_page_size
    ]

    return properties, total_count


# @method_decorator(csrf_exempt, name="dispatch")
# class AdPropertyPerformanceAPIView(APIView):
#     """
#     Paginated AdProperty listing with:

#     - Search
#     - Property type filter
#     - Type filter
#     - Location filter
#     - Displaying panels filter
#     - Admin status filter
#     - Status filter
#     - User ID filter
#     - Meilisearch
#     - Database fallback
#     - Redis/cache
#     - Pagination
#     - Chunking
#     """

#     @extend_schema(
#         responses=AdPropertySerializer(many=True)
#     )
#     def get(self, request):

#         try:

#             # ============================================================
#             # PAGINATION
#             # ============================================================

#             page = max(
#                 int(
#                     request.query_params.get(
#                         "page",
#                         1
#                     )
#                 ),
#                 1
#             )

#             page_size = int(
#                 request.query_params.get(
#                     "page_size",
#                     20
#                 )
#             )

#             chunk = max(
#                 int(
#                     request.query_params.get(
#                         "chunk",
#                         100
#                     )
#                 ),
#                 1
#             )

#             chunk_number = request.query_params.get(
#                 "chunk_number"
#             )

#             allowed_page_sizes = [
#                 10,
#                 20,
#                 30,
#                 40,
#                 50,
#                 100,
#                 500,
#                 1000,
#                 5000,
#             ]

#             if page_size not in allowed_page_sizes:
#                 page_size = 20

#             offset = (
#                 (page - 1)
#                 * page_size
#             )

#             # ============================================================
#             # CHUNK HANDLING
#             # ============================================================

#             if (
#                 page_size > 100
#                 and chunk_number is not None
#             ):

#                 chunk_number = max(
#                     int(chunk_number),
#                     0
#                 )

#                 actual_offset = (
#                     offset
#                     + (
#                         chunk_number
#                         * chunk
#                     )
#                 )

#                 actual_page_size = chunk

#             else:

#                 chunk_number = 0

#                 actual_offset = offset

#                 actual_page_size = page_size

#             # ============================================================
#             # SEARCH
#             # ============================================================

#             search_query = (
#                 request.query_params.get(
#                     "search_query"
#                 )
#                 or request.query_params.get(
#                     "search"
#                 )
#                 or ""
#             ).strip()

#             # ============================================================
#             # PROPERTY TYPE
#             # ============================================================

#             property_type = (
#                 request.query_params.get(
#                     "property_type",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # TYPE
#             # ============================================================

#             property_type_mode = (
#                 request.query_params.get(
#                     "type",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # CATEGORY
#             # ============================================================

#             category_name = (
#                 request.query_params.get(
#                     "category_name",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # CITY
#             # ============================================================

#             city = (
#                 request.query_params.get(
#                     "city",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # LOCATION
#             # ============================================================

#             location = (
#                 request.query_params.get(
#                     "location",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # POSTED BY
#             # ============================================================

#             posted_by = (
#                 request.query_params.get(
#                     "posted_by",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # ADMIN STATUS
#             # ============================================================

#             admin_status = (
#                 request.query_params.get(
#                     "Admin_status",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # USER ID
#             # ============================================================

#             user_id = (
#                 request.query_params.get(
#                     "user_id",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # VALIDATE USER ID
#             # ============================================================

#             if user_id:

#                 try:
#                     user_id = int(user_id)

#                 except (
#                     ValueError,
#                     TypeError
#                 ):
#                     return Response(
#                         {
#                             "success": False,
#                             "message": (
#                                 "user_id must be a valid integer."
#                             ),
#                         },
#                         status=status.HTTP_400_BAD_REQUEST,
#                     )

#             # ============================================================
#             # DISPLAYING PANELS
#             # ============================================================

#             displaying_pannels = (
#                 request.query_params.get(
#                     "displaying_pannels",
#                     ""
#                 )
#                 .strip()
#             )
#             priority = request.query_params.get("priority", "").strip()

#             # ============================================================
#             # STATUS
#             # ============================================================

#             status_filter = (
#                 request.query_params.get(
#                     "status",
#                     ""
#                 )
#                 .strip()
#             )

#             # ============================================================
#             # STATUS VALIDATION
#             # ============================================================

#             if status_filter.lower() not in (
#                 "",
#                 "true",
#                 "false",
#             ):

#                 raise ValueError(
#                     "status must be true or false"
#                 )

#             # ============================================================
#             # CACHE KEY
#             # ============================================================

#             cache_key = versioned_cache_key(

#                 build_ad_property_cache_key(

#                     search_query=search_query,

#                     property_type=property_type,

#                     type_filter=property_type_mode,

#                     location=location,

#                     displaying_pannels=displaying_pannels,
#                     priority=priority,

#                     admin_status=admin_status,

#                     status_filter=status_filter,

#                     # IMPORTANT
#                     user_id=user_id,

#                     page=page,

#                     page_size=page_size,

#                     chunk=chunk,

#                     chunk_number=chunk_number,
#                 ),

#                 "ad_properties",
#             )

#             # ============================================================
#             # GET FROM CACHE
#             # ============================================================

#             cached_data = cache_manager.get(
#                 cache_key
#             )

#             if cached_data:

#                 try:

#                     return Response(
#                         json.loads(cached_data),
#                         status=status.HTTP_200_OK
#                     )

#                 except (
#                     json.JSONDecodeError,
#                     TypeError
#                 ):

#                     pass

#             # ============================================================
#             # MEILISEARCH
#             # ============================================================

#             properties, total_count = (
#                 perform_meilisearch_ad_properties(

#                     search_query=search_query,

#                     property_type=property_type,

#                     type_filter=property_type_mode,

#                     location=location,

#                     displaying_pannels=displaying_pannels,
#                     priority=priority,
#                     admin_status=(
#                         admin_status
#                         or "All"
#                     ),

#                     status_filter=status_filter,

#                     actual_offset=actual_offset,

#                     actual_page_size=actual_page_size,

#                     # IMPORTANT
#                     user_id=user_id,
#                 )
#             )

#             # ============================================================
#             # DATABASE FALLBACK
#             # ============================================================

#             if properties is None:

#                 properties, total_count = (
#                     perform_db_search_ad_properties(

#                         search_query,

#                         property_type,

#                         property_type_mode,

#                         location,

#                         displaying_pannels,
#                         priority,

#                         admin_status or "All",

#                         status_filter,

#                         actual_offset,

#                         actual_page_size,

#                         category_name,

#                         city,

#                         posted_by,

#                         user_id,
#                     )
#                 )

#             # ============================================================
#             # SERIALIZER
#             # ============================================================

#             serializer = AdPropertySerializer(
#                 properties,
#                 many=True,
#                 context={
#                     "request": request
#                 }
#             )

#             # ============================================================
#             # TOTAL PAGES
#             # ============================================================

#             total_pages = (
#                 (
#                     total_count
#                     + page_size
#                     - 1
#                 )
#                 // page_size
#             )

#             # ============================================================
#             # RESPONSE
#             # ============================================================

#             response_data = {

#                 "success": True,

#                 # ========================================================
#                 # TOTAL COUNT ABOVE DATA
#                 # ========================================================

#                 "count": total_count,

#                 "data": serializer.data,

#                 "pagination": {

#                     "current_page": page,

#                     "page_size": page_size,

#                     "chunk": (
#                         chunk
#                         if page_size > 100
#                         else None
#                     ),

#                     "chunk_number": (
#                         chunk_number
#                         if page_size > 100
#                         else None
#                     ),

#                     "returned_count": len(
#                         serializer.data
#                     ),

#                     "total_count": total_count,

#                     "total_pages": total_pages,

#                     "has_next": (
#                         page < total_pages
#                     ),

#                     "has_previous": (
#                         page > 1
#                     ),

#                     "next_page": (
#                         page + 1
#                         if page < total_pages
#                         else None
#                     ),

#                     "previous_page": (
#                         page - 1
#                         if page > 1
#                         else None
#                     ),
#                 },
#             }

#             # ============================================================
#             # SAVE TO CACHE
#             # ============================================================

#             cache_manager.set(

#                 cache_key,

#                 json.dumps(
#                     response_data,
#                     default=str
#                 ),

#                 timeout=300,
#             )

#             # ============================================================
#             # RESPONSE
#             # ============================================================

#             return Response(
#                 response_data,
#                 status=status.HTTP_200_OK
#             )

#         # ================================================================
#         # INVALID PARAMETERS
#         # ================================================================

#         except (
#             ValueError,
#             TypeError
#         ):

#             return Response(
#                 {
#                     "success": False,
#                     "message": (
#                         "Invalid pagination "
#                         "or filter parameter"
#                     ),
#                 },
#                 status=status.HTTP_400_BAD_REQUEST,
#             )

#         # ================================================================
#         # GENERAL EXCEPTION
#         # ================================================================

#         except Exception as exc:

#             return Response(
#                 {
#                     "success": False,
#                     "message": str(exc),
#                 },
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             )


@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyPerformanceAPIView(APIView):

    """
    Paginated AdProperty listing with:

    - Search
    - Property type filter
    - Type filter
    - Location filter
    - Displaying panels filter
    - Admin status filter
    - Status filter
    - User ID filter
    - Meilisearch
    - Database fallback
    - Redis/cache
    - Pagination
    - Chunking
    - Nearby property sorting
    """

    @extend_schema(
        responses=AdPropertySerializer(many=True)
    )
    def get(self, request):

        try:

            # ============================================================
            # PAGINATION
            # ============================================================

            page = max(
                int(
                    request.query_params.get(
                        "page",
                        1
                    )
                ),
                1
            )

            page_size = int(
                request.query_params.get(
                    "page_size",
                    20
                )
            )

            chunk = max(
                int(
                    request.query_params.get(
                        "chunk",
                        100
                    )
                ),
                1
            )

            chunk_number = request.query_params.get(
                "chunk_number"
            )

            allowed_page_sizes = [
                10,
                20,
                30,
                40,
                50,
                100,
                500,
                1000,
                5000,
            ]

            if page_size not in allowed_page_sizes:
                page_size = 20

            offset = (
                (page - 1)
                * page_size
            )

            # ============================================================
            # CHUNK HANDLING
            # ============================================================

            if (
                page_size > 100
                and chunk_number is not None
            ):

                chunk_number = max(
                    int(chunk_number),
                    0
                )

                actual_offset = (
                    offset
                    +
                    (
                        chunk_number
                        * chunk
                    )
                )

                actual_page_size = chunk

            else:

                chunk_number = 0

                actual_offset = offset

                actual_page_size = page_size

            # ============================================================
            # SEARCH
            # ============================================================

            search_query = (
                request.query_params.get(
                    "search_query"
                )
                or
                request.query_params.get(
                    "search"
                )
                or ""
            ).strip()

            # ============================================================
            # PROPERTY TYPE
            # ============================================================

            property_type = (
                request.query_params.get(
                    "property_type",
                    ""
                )
                .strip()
            )

            # ============================================================
            # TYPE
            # ============================================================

            property_type_mode = (
                request.query_params.get(
                    "type",
                    ""
                )
                .strip()
            )

            # ============================================================
            # CATEGORY
            # ============================================================

            category_name = (
                request.query_params.get(
                    "category_name",
                    ""
                )
                .strip()
            )

            # ============================================================
            # CITY
            # ============================================================

            city = (
                request.query_params.get(
                    "city",
                    ""
                )
                .strip()
            )

            # ============================================================
            # LOCATION
            # ============================================================

            location = (
                request.query_params.get(
                    "location",
                    ""
                )
                .strip()
            )

            # ============================================================
            # POSTED BY
            # ============================================================

            posted_by = (
                request.query_params.get(
                    "posted_by",
                    ""
                )
                .strip()
            )

            # ============================================================
            # ADMIN STATUS
            # ============================================================

            admin_status = (
                request.query_params.get(
                    "Admin_status",
                    ""
                )
                .strip()
            )

            # ============================================================
            # USER ID
            # ============================================================

            user_id = (
                request.query_params.get(
                    "user_id",
                    ""
                )
                .strip()
            )

            # ============================================================
            # VALIDATE USER ID
            # ============================================================

            if user_id:

                try:

                    user_id = int(user_id)

                except (
                    ValueError,
                    TypeError
                ):

                    return Response(
                        {
                            "success": False,
                            "message": (
                                "user_id must be a valid integer."
                            ),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            # ============================================================
            # DISPLAYING PANELS
            # ============================================================

            displaying_pannels = (
                request.query_params.get(
                    "displaying_pannels",
                    ""
                )
                .strip()
            )

            priority = (
                request.query_params.get(
                    "priority",
                    ""
                )
                .strip()
            )

            # ============================================================
            # STATUS
            # ============================================================

            status_filter = (
                request.query_params.get(
                    "status",
                    ""
                )
                .strip()
            )

            # ============================================================
            # STATUS VALIDATION
            # ============================================================

            if status_filter.lower() not in (
                "",
                "true",
                "false",
            ):

                raise ValueError(
                    "status must be true or false"
                )

            # ============================================================
            # NEARBY COORDINATES
            # ============================================================

            nearby = parse_property_nearby_location(
                request
            )

            # ============================================================
            # CACHE KEY
            # ============================================================

            cache_key = versioned_cache_key(

                build_ad_property_cache_key(

                    search_query=search_query,

                    property_type=property_type,

                    type_filter=property_type_mode,

                    location=location,

                    displaying_pannels=displaying_pannels,

                    priority=priority,

                    admin_status=admin_status,

                    status_filter=status_filter,

                    user_id=user_id,

                    page=page,

                    page_size=page_size,

                    chunk=chunk,

                    chunk_number=chunk_number,
                ),

                "ad_properties",
            )

            # ============================================================
            # NEARBY CACHE KEY
            # ============================================================

            if nearby:

                geo_suffix = build_nearby_cache_suffix(
                    nearby=nearby,
                    category_name=category_name,
                    city=city,
                    posted_by=posted_by,
                )

                cache_key = (
                    f"{cache_key}:nearby:{geo_suffix}"
                )

            # ============================================================
            # GET FROM CACHE
            # ============================================================

            cached_data = cache_manager.get(
                cache_key
            )

            if cached_data:

                try:

                    return Response(
                        json.loads(cached_data),
                        status=status.HTTP_200_OK
                    )

                except (
                    json.JSONDecodeError,
                    TypeError
                ):

                    pass

            # ============================================================
            # NEARBY SEARCH
            # ============================================================

            if nearby:

                properties, total_count = (
                    perform_nearby_ad_property_search(

                        user_lat=nearby["lat"],

                        user_lng=nearby["lng"],

                        search_query=search_query,

                        property_type=property_type,

                        property_type_mode=property_type_mode,

                        location=location,

                        displaying_pannels=displaying_pannels,

                        priority=priority,

                        admin_status=(
                            admin_status
                            or "All"
                        ),

                        status_filter=status_filter,

                        category_name=category_name,

                        city=city,

                        posted_by=posted_by,

                        user_id=user_id,

                        actual_offset=actual_offset,

                        actual_page_size=actual_page_size,
                    )
                )

            # ============================================================
            # ORIGINAL MEILISEARCH FLOW
            # ============================================================

            else:

                properties, total_count = (
                    perform_meilisearch_ad_properties(

                        search_query=search_query,

                        property_type=property_type,

                        type_filter=property_type_mode,

                        location=location,

                        displaying_pannels=displaying_pannels,

                        priority=priority,

                        admin_status=(
                            admin_status
                            or "All"
                        ),

                        status_filter=status_filter,

                        actual_offset=actual_offset,

                        actual_page_size=actual_page_size,

                        user_id=user_id,
                    )
                )

                # ========================================================
                # ORIGINAL DATABASE FALLBACK
                # ========================================================

                if properties is None:

                    properties, total_count = (
                        perform_db_search_ad_properties(

                            search_query,

                            property_type,

                            property_type_mode,

                            location,

                            displaying_pannels,

                            priority,

                            admin_status or "All",

                            status_filter,

                            actual_offset,

                            actual_page_size,

                            category_name,

                            city,

                            posted_by,

                            user_id,
                        )
                    )

            # ============================================================
            # SERIALIZER
            # ============================================================

            if nearby:

                serializer_class = (
                    AdPropertyNearbySerializer
                )

            else:

                serializer_class = (
                    AdPropertySerializer
                )

            serializer = serializer_class(
                properties,
                many=True,
                context={
                    "request": request
                }
            )

            # ============================================================
            # TOTAL PAGES
            # ============================================================

            total_pages = (
                (
                    total_count
                    +
                    page_size
                    - 1
                )
                //
                page_size
            )

            # ============================================================
            # RESPONSE
            # ============================================================

            response_data = {

                "success": True,

                "count": total_count,

                "data": serializer.data,

                "pagination": {

                    "current_page": page,

                    "page_size": page_size,

                    "chunk": (
                        chunk
                        if page_size > 100
                        else None
                    ),

                    "chunk_number": (
                        chunk_number
                        if page_size > 100
                        else None
                    ),

                    "returned_count": len(
                        serializer.data
                    ),

                    "total_count": total_count,

                    "total_pages": total_pages,

                    "has_next": (
                        page < total_pages
                    ),

                    "has_previous": (
                        page > 1
                    ),

                    "next_page": (
                        page + 1
                        if page < total_pages
                        else None
                    ),

                    "previous_page": (
                        page - 1
                        if page > 1
                        else None
                    ),
                },
            }

            # ============================================================
            # SAVE TO CACHE
            # ============================================================

            cache_manager.set(

                cache_key,

                json.dumps(
                    response_data,
                    default=str
                ),

                timeout=300,
            )

            # ============================================================
            # RESPONSE
            # ============================================================

            return Response(
                response_data,
                status=status.HTTP_200_OK
            )

        # ================================================================
        # INVALID PARAMETERS
        # ================================================================

        except (
            ValueError,
            TypeError
        ):

            return Response(
                {
                    "success": False,
                    "message": (
                        "Invalid pagination "
                        "or filter parameter"
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ================================================================
        # GENERAL EXCEPTION
        # ================================================================

        except Exception as exc:

            return Response(
                {
                    "success": False,
                    "message": str(exc),
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )



@method_decorator(csrf_exempt, name="dispatch")
class AdProperty_imagesAPIView(APIView):

    parser_classes = [
        MultiPartParser,
        FormParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdProperty_imagesSerializer
    )
    def get(self, request, property_id):

        try:

            AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        images = (
            AdProperty_images.objects
            .filter(
                property_id=property_id
            )
            .order_by("order")
        )

        serializer = AdProperty_imagesSerializer(
            images,
            many=True,
            context={"request": request}
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdProperty_imagesUploadSerializer,
        responses=AdProperty_imagesSerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        images = request.FILES.getlist(
            "images"
        )

        if not images:

            return Response(
                {
                    "success": False,
                    "message": "No images uploaded"
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        existing_count = (
            AdProperty_images.objects
            .filter(
                property=property_obj
            )
            .count()
        )

        if existing_count + len(images) > 5:

            return Response(
                {
                    "success": False,
                    "message": "Maximum 5 hero images are allowed"
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        objects = []

        for index, image in enumerate(
            images,
            start=existing_count + 1
        ):

            objects.append(
                AdProperty_images(
                    property=property_obj,
                    image=image,
                    order=index
                )
            )

        AdProperty_images.objects.bulk_create(
            objects
        )

        serializer = AdProperty_imagesSerializer(
            objects,
            many=True,
            context={"request": request}
        )

        return Response(
            {
                "success": True,
                "message": "Hero images uploaded successfully",
                "data": serializer.data
            },
            status=status.HTTP_201_CREATED
        )


@method_decorator(csrf_exempt, name="dispatch")
class AdProperty_imagesDetailAPIView(APIView):

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            image_obj = (
                AdProperty_images.objects.get(
                    id=pk
                )
            )

            if image_obj.image:

                image_obj.image.delete(
                    save=False
                )

            image_obj.delete()

            return Response(
                {
                    "success": True,
                    "message": "Hero image deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdProperty_images.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Hero image not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )


@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyBuilderDetailsAPIView(APIView):

    parser_classes = [
        JSONParser,
        FormParser,
        MultiPartParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyBuilderDetailsSerializer
    )
    def get(self, request, property_id):

        try:

            builder = (
                AdPropertyBuilderDetails.objects
                .get(
                    property_id=property_id
                )
            )

            serializer = (
                AdPropertyBuilderDetailsSerializer(
                    builder
                )
            )

            return Response(
                {
                    "success": True,
                    "data": serializer.data
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyBuilderDetails.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Builder details not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyBuilderDetailsRequestSerializer,
        responses=AdPropertyBuilderDetailsSerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        if AdPropertyBuilderDetails.objects.filter(
            property=property_obj
        ).exists():

            return Response(
                {
                    "success": False,
                    "message": "Builder details already exist"
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = (
            AdPropertyBuilderDetailsRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        builder = serializer.save(
            property=property_obj
        )

        response_serializer = (
            AdPropertyBuilderDetailsSerializer(
                builder
            )
        )

        return Response(
            {
                "success": True,
                "message": "Builder details created successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_201_CREATED
        )

    # ============================================================
    # PUT
    # ============================================================

    @extend_schema(
        request=AdPropertyBuilderDetailsRequestSerializer,
        responses=AdPropertyBuilderDetailsSerializer
    )
    def put(self, request, property_id):

        try:

            builder = (
                AdPropertyBuilderDetails.objects
                .get(
                    property_id=property_id
                )
            )

        except AdPropertyBuilderDetails.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Builder details not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyBuilderDetailsRequestSerializer(
                builder,
                data=request.data,
                partial=True
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        builder = serializer.save()

        response_serializer = (
            AdPropertyBuilderDetailsSerializer(
                builder
            )
        )

        return Response(
            {
                "success": True,
                "message": "Builder details updated successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # DELETE
    # ============================================================

    @extend_schema(
        responses=None
    )
    def delete(self, request, property_id):

        try:

            builder = (
                AdPropertyBuilderDetails.objects
                .get(
                    property_id=property_id
                )
            )

            builder.delete()

            return Response(
                {
                    "success": True,
                    "message": "Builder details deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyBuilderDetails.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Builder details not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )


@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyConfigurationAPIView(APIView):

    parser_classes = [
        JSONParser,
        FormParser,
        MultiPartParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyConfigurationSerializer
    )
    def get(self, request, property_id):

        configurations = (
            AdPropertyConfiguration.objects
            .filter(
                property_id=property_id
            )
            .prefetch_related(
                "floor_plan_images"
            )
            .order_by("id")
        )

        serializer = (
            AdPropertyConfigurationSerializer(
                configurations,
                many=True
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyConfigurationRequestSerializer,
        responses=AdPropertyConfigurationSerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyConfigurationRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        configuration = serializer.save(
            property=property_obj
        )

        response_serializer = (
            AdPropertyConfigurationSerializer(
                configuration
            )
        )

        return Response(
            {
                "success": True,
                "message": "Configuration created successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_201_CREATED
        )


@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyConfigurationDetailAPIView(APIView):

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyConfigurationSerializer
    )
    def get(self, request, pk):

        try:

            configuration = (
                AdPropertyConfiguration.objects
                .prefetch_related(
                    "floor_plan_images"
                )
                .get(
                    id=pk
                )
            )

        except AdPropertyConfiguration.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Configuration not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyConfigurationSerializer(
                configuration
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # PUT
    # ============================================================

    @extend_schema(
        request=AdPropertyConfigurationRequestSerializer,
        responses=AdPropertyConfigurationSerializer
    )
    def put(self, request, pk):

        try:

            configuration = (
                AdPropertyConfiguration.objects
                .get(
                    id=pk
                )
            )

        except AdPropertyConfiguration.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Configuration not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyConfigurationRequestSerializer(
                configuration,
                data=request.data,
                partial=True
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        configuration = serializer.save()

        response_serializer = (
            AdPropertyConfigurationSerializer(
                configuration
            )
        )

        return Response(
            {
                "success": True,
                "message": "Configuration updated successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # DELETE
    # ============================================================

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            configuration = (
                AdPropertyConfiguration.objects
                .get(
                    id=pk
                )
            )

            configuration.delete()

            return Response(
                {
                    "success": True,
                    "message": "Configuration deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyConfiguration.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Configuration not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyFloorPlanImageAPIView(APIView):

    parser_classes = [
        MultiPartParser,
        FormParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyFloorPlanImageSerializer
    )
    def get(self, request, configuration_id):

        images = (
            AdPropertyFloorPlanImage.objects
            .filter(
                configuration_id=configuration_id
            )
            .order_by("id")
        )

        serializer = (
            AdPropertyFloorPlanImageSerializer(
                images,
                many=True,
                context={"request": request}
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyFloorPlanRequestSerializer,
        responses=AdPropertyFloorPlanImageSerializer
    )
    def post(self, request, configuration_id):

        try:

            configuration = (
                AdPropertyConfiguration.objects
                .get(
                    id=configuration_id
                )
            )

        except AdPropertyConfiguration.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Configuration not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyFloorPlanRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        plan_type = serializer.validated_data["plan_type"]
        image = serializer.validated_data["image"]

        if AdPropertyFloorPlanImage.objects.filter(
            configuration=configuration,
            plan_type=plan_type
        ).exists():

            return Response(
                {
                    "success": False,
                    "message": (
                        f"{plan_type} floor plan already exists"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        floor_plan = (
            AdPropertyFloorPlanImage.objects.create(
                configuration=configuration,
                plan_type=plan_type,
                image=image
            )
        )

        response_serializer = (
            AdPropertyFloorPlanImageSerializer(
                floor_plan,
                context={"request": request}
            )
        )

        return Response(
            {
                "success": True,
                "message": "Floor plan uploaded successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_201_CREATED
        )



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyFloorPlanImageDetailAPIView(APIView):

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            floor_plan = (
                AdPropertyFloorPlanImage.objects
                .get(
                    id=pk
                )
            )

            if floor_plan.image:

                floor_plan.image.delete(
                    save=False
                )

            floor_plan.delete()

            return Response(
                {
                    "success": True,
                    "message": "Floor plan deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyFloorPlanImage.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Floor plan not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyLocationAdvantageAPIView(APIView):

    parser_classes = [
        JSONParser,
        FormParser,
        MultiPartParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyLocationAdvantageSerializer
    )
    def get(self, request, property_id):

        locations = (
            AdPropertyLocationAdvantage.objects
            .filter(
                property_id=property_id
            )
            .order_by("order")
        )

        serializer = (
            AdPropertyLocationAdvantageSerializer(
                locations,
                many=True
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyLocationAdvantageRequestSerializer,
        responses=AdPropertyLocationAdvantageSerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        count = (
            AdPropertyLocationAdvantage.objects
            .filter(
                property=property_obj
            )
            .count()
        )

        if count >= 8:

            return Response(
                {
                    "success": False,
                    "message": (
                        "Maximum 8 location advantages allowed"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = (
            AdPropertyLocationAdvantageRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        location = serializer.save(
            property=property_obj
        )

        response_serializer = (
            AdPropertyLocationAdvantageSerializer(
                location
            )
        )

        return Response(
            {
                "success": True,
                "message": "Location advantage added successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_201_CREATED
        )



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyLocationAdvantageDetailAPIView(APIView):

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyLocationAdvantageSerializer
    )
    def get(self, request, pk):

        try:

            obj = (
                AdPropertyLocationAdvantage.objects
                .get(
                    id=pk
                )
            )

        except AdPropertyLocationAdvantage.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Location advantage not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyLocationAdvantageSerializer(
                obj
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # PUT
    # ============================================================

    @extend_schema(
        request=AdPropertyLocationAdvantageRequestSerializer,
        responses=AdPropertyLocationAdvantageSerializer
    )
    def put(self, request, pk):

        try:

            obj = (
                AdPropertyLocationAdvantage.objects
                .get(
                    id=pk
                )
            )

        except AdPropertyLocationAdvantage.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Location advantage not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyLocationAdvantageRequestSerializer(
                obj,
                data=request.data,
                partial=True
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        obj = serializer.save()

        response_serializer = (
            AdPropertyLocationAdvantageSerializer(
                obj
            )
        )

        return Response(
            {
                "success": True,
                "message": "Location advantage updated successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # DELETE
    # ============================================================

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            obj = (
                AdPropertyLocationAdvantage.objects
                .get(
                    id=pk
                )
            )

            obj.delete()

            return Response(
                {
                    "success": True,
                    "message": "Location advantage deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyLocationAdvantage.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Location advantage not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyHighlightAPIView(APIView):

    parser_classes = [
        JSONParser,
        FormParser,
        MultiPartParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyHighlightSerializer
    )
    def get(self, request, property_id):

        highlights = (
            AdPropertyHighlight.objects
            .filter(
                property_id=property_id
            )
            .order_by("order")
        )

        serializer = (
            AdPropertyHighlightSerializer(
                highlights,
                many=True
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyHighlightRequestSerializer,
        responses=AdPropertyHighlightSerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyHighlightRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        highlight = serializer.save(
            property=property_obj
        )

        response_serializer = (
            AdPropertyHighlightSerializer(
                highlight
            )
        )

        return Response(
            {
                "success": True,
                "message": "Highlight added successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_201_CREATED
        )



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyHighlightDetailAPIView(APIView):

    @extend_schema(
        request=AdPropertyHighlightRequestSerializer,
        responses=AdPropertyHighlightSerializer
    )
    def put(self, request, pk):

        try:

            obj = (
                AdPropertyHighlight.objects
                .get(
                    id=pk
                )
            )

        except AdPropertyHighlight.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Highlight not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyHighlightRequestSerializer(
                obj,
                data=request.data,
                partial=True
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        obj = serializer.save()

        return Response(
            {
                "success": True,
                "message": "Highlight updated successfully",
                "data": AdPropertyHighlightSerializer(
                    obj
                ).data
            },
            status=status.HTTP_200_OK
        )

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            obj = (
                AdPropertyHighlight.objects
                .get(
                    id=pk
                )
            )

            obj.delete()

            return Response(
                {
                    "success": True,
                    "message": "Highlight deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyHighlight.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Highlight not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )




@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyAmenityAPIView(APIView):

    parser_classes = [
        JSONParser,
        FormParser,
        MultiPartParser,
    ]

    @extend_schema(
        responses=AdPropertyAmenitySerializer
    )
    def get(self, request, property_id):

        amenities = (
            AdPropertyAmenity.objects
            .filter(
                property_id=property_id
            )
            .order_by("order")
        )

        serializer = (
            AdPropertyAmenitySerializer(
                amenities,
                many=True
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    @extend_schema(
        request=AdPropertyAmenityRequestSerializer,
        responses=AdPropertyAmenitySerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyAmenityRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        amenity = serializer.save(
            property=property_obj
        )

        return Response(
            {
                "success": True,
                "message": "Amenity added successfully",
                "data": AdPropertyAmenitySerializer(
                    amenity
                ).data
            },
            status=status.HTTP_201_CREATED
        )





@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyAmenityDetailAPIView(APIView):

    @extend_schema(
        request=AdPropertyAmenityRequestSerializer,
        responses=AdPropertyAmenitySerializer
    )
    def put(self, request, pk):

        try:

            obj = (
                AdPropertyAmenity.objects
                .get(
                    id=pk
                )
            )

        except AdPropertyAmenity.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Amenity not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyAmenityRequestSerializer(
                obj,
                data=request.data,
                partial=True
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        obj = serializer.save()

        return Response(
            {
                "success": True,
                "message": "Amenity updated successfully",
                "data": AdPropertyAmenitySerializer(
                    obj
                ).data
            },
            status=status.HTTP_200_OK
        )

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            obj = (
                AdPropertyAmenity.objects
                .get(
                    id=pk
                )
            )

            obj.delete()

            return Response(
                {
                    "success": True,
                    "message": "Amenity deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyAmenity.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Amenity not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )




@method_decorator(csrf_exempt, name="dispatch")
class AdPropertySpecificationAPIView(APIView):

    parser_classes = [
        JSONParser,
        FormParser,
        MultiPartParser,
    ]

    @extend_schema(
        responses=AdPropertySpecificationSerializer
    )
    def get(self, request, property_id):

        specifications = (
            AdPropertySpecification.objects
            .filter(
                property_id=property_id
            )
            .order_by("order")
        )

        serializer = (
            AdPropertySpecificationSerializer(
                specifications,
                many=True
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    @extend_schema(
        request=AdPropertySpecificationRequestSerializer,
        responses=AdPropertySpecificationSerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertySpecificationRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        specification = serializer.save(
            property=property_obj
        )

        return Response(
            {
                "success": True,
                "message": "Specification added successfully",
                "data": AdPropertySpecificationSerializer(
                    specification
                ).data
            },
            status=status.HTTP_201_CREATED
        )

@method_decorator(csrf_exempt, name="dispatch")
class AdPropertySpecificationDetailAPIView(APIView):

    @extend_schema(
        request=AdPropertySpecificationRequestSerializer,
        responses=AdPropertySpecificationSerializer
    )
    def put(self, request, pk):

        try:

            obj = (
                AdPropertySpecification.objects
                .get(
                    id=pk
                )
            )

        except AdPropertySpecification.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Specification not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertySpecificationRequestSerializer(
                obj,
                data=request.data,
                partial=True
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        obj = serializer.save()

        return Response(
            {
                "success": True,
                "message": "Specification updated successfully",
                "data": AdPropertySpecificationSerializer(
                    obj
                ).data
            },
            status=status.HTTP_200_OK
        )

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            obj = (
                AdPropertySpecification.objects
                .get(
                    id=pk
                )
            )

            obj.delete()

            return Response(
                {
                    "success": True,
                    "message": "Specification deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertySpecification.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Specification not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )


@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyBrochureAPIView(APIView):

    parser_classes = [
        MultiPartParser,
        FormParser,
    ]

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertyBrochureSerializer
    )
    def get(self, request, property_id):

        brochures = (
            AdPropertyBrochure.objects
            .filter(
                property_id=property_id
            )
            .order_by("-uploaded_at")
        )

        serializer = (
            AdPropertyBrochureSerializer(
                brochures,
                many=True,
                context={"request": request}
            )
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyBrochureRequestSerializer,
        responses=AdPropertyBrochureSerializer
    )
    def post(self, request, property_id):

        try:

            property_obj = AdProperty.objects.get(
                property_id=property_id
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = (
            AdPropertyBrochureRequestSerializer(
                data=request.data
            )
        )

        if not serializer.is_valid():

            return Response(
                {
                    "success": False,
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        brochure = AdPropertyBrochure.objects.create(
            property=property_obj,
            title=serializer.validated_data["title"],
            document=serializer.validated_data["document"]
        )

        response_serializer = (
            AdPropertyBrochureSerializer(
                brochure,
                context={"request": request}
            )
        )

        return Response(
            {
                "success": True,
                "message": "Brochure uploaded successfully",
                "data": response_serializer.data
            },
            status=status.HTTP_201_CREATED
        )


@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyBrochureDetailAPIView(APIView):

    @extend_schema(
        responses=None
    )
    def delete(self, request, pk):

        try:

            brochure = (
                AdPropertyBrochure.objects
                .get(
                    id=pk
                )
            )

            if brochure.document:

                brochure.document.delete(
                    save=False
                )

            brochure.delete()

            return Response(
                {
                    "success": True,
                    "message": "Brochure deleted successfully"
                },
                status=status.HTTP_200_OK
            )

        except AdPropertyBrochure.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Brochure not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )



@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyCombinedAPIView(APIView):

    parser_classes = [
        MultiPartParser,
        FormParser,
    ]

    # ============================================================
    # HELPER
    # ============================================================

    def parse_json_field(self, value, default):

        if value is None:
            return default

        if isinstance(value, (dict, list)):
            return value

        if isinstance(value, str):

            try:
                return json.loads(value)

            except json.JSONDecodeError:
                raise ValueError(
                    "Invalid JSON format"
                )

        return default

    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertySerializer(many=True)
    )
    def get(self, request):

        property_objects = (
            AdProperty.objects
            .select_related(
                "user_id",
                "category_id"
            )
            .prefetch_related(
                "hero_images",
                "configurations__floor_plan_images",
                "location_advantages",
                "property_highlights",
                "property_amenities",
                "specifications",
                "brochures",
            )
            .all()
            .order_by("-property_id")
        )

        serializer = AdPropertySerializer(
            property_objects,
            many=True,
            context={"request": request}
        )

        return Response(
            {
                "success": True,
                "count": property_objects.count(),
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ============================================================
    # POST
    # ============================================================

    @extend_schema(
        request=AdPropertyCombinedRequestSerializer,
        responses=AdPropertySerializer
    )
    @transaction.atomic
    def post(self, request):

        try:

            # ====================================================
            # MAIN PROPERTY
            # ====================================================

            property_data = request.data.copy()

            property_data.pop(
                "builder_details",
                None
            )

            property_data.pop(
                "configurations",
                None
            )

            property_data.pop(
                "location_advantages",
                None
            )

            property_data.pop(
                "highlights",
                None
            )

            property_data.pop(
                "amenities",
                None
            )

            property_data.pop(
                "specifications",
                None
            )

            property_data.pop(
                "hero_images",
                None
            )

            property_data.pop(
                "brochures",
                None
            )

            property_data.pop(
                "brochure_titles",
                None
            )

            property_data["status"] = True

            property_serializer = (
                AdPropertyRequestSerializer(
                    data=property_data
                )
            )

            if not property_serializer.is_valid():

                return Response(
                    {
                        "success": False,
                        "section": "property",
                        "errors": property_serializer.errors
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            property_obj = property_serializer.save()

            # ====================================================
            # HERO IMAGES
            # ====================================================

            hero_images = request.FILES.getlist(
                "hero_images"
            )

            if len(hero_images) > 5:

                raise ValueError(
                    "Maximum 5 hero images are allowed"
                )

            for index, image in enumerate(
                hero_images,
                start=1
            ):

                AdProperty_images.objects.create(
                    property=property_obj,
                    image=image,
                    order=index
                )

            # ====================================================
            # BUILDER
            # ====================================================

            builder_details = self.parse_json_field(
                request.data.get(
                    "builder_details"
                ),
                {}
            )

            if builder_details:

                builder_serializer = (
                    AdPropertyBuilderDetailsRequestSerializer(
                        data=builder_details
                    )
                )

                if not builder_serializer.is_valid():

                    return Response(
                        {
                            "success": False,
                            "section": "builder_details",
                            "errors": builder_serializer.errors
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )

                builder_serializer.save(
                    property=property_obj
                )

            # ====================================================
            # CONFIGURATIONS
            # ====================================================

            configurations = self.parse_json_field(
                request.data.get(
                    "configurations"
                ),
                []
            )

            if not isinstance(
                configurations,
                list
            ):

                raise ValueError(
                    "configurations must be a JSON array"
                )

            for config_index, config_data in enumerate(
                configurations
            ):

                config_data = config_data.copy()

                config_data.pop(
                    "floor_plan_2d",
                    None
                )

                config_data.pop(
                    "floor_plan_3d",
                    None
                )

                config_serializer = (
                    AdPropertyConfigurationRequestSerializer(
                        data=config_data
                    )
                )

                if not config_serializer.is_valid():

                    return Response(
                        {
                            "success": False,
                            "section": (
                                f"configuration_{config_index}"
                            ),
                            "errors": config_serializer.errors
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )

                configuration = config_serializer.save(
                    property=property_obj
                )

                # ----------------------------------------------
                # 2D
                # ----------------------------------------------

                image_2d = request.FILES.get(
                    f"configuration_{config_index}_2d"
                )

                if image_2d:

                    AdPropertyFloorPlanImage.objects.create(
                        configuration=configuration,
                        plan_type="2D",
                        image=image_2d
                    )

                # ----------------------------------------------
                # 3D
                # ----------------------------------------------

                image_3d = request.FILES.get(
                    f"configuration_{config_index}_3d"
                )

                if image_3d:

                    AdPropertyFloorPlanImage.objects.create(
                        configuration=configuration,
                        plan_type="3D",
                        image=image_3d
                    )

            # ====================================================
            # LOCATION ADVANTAGES
            # ====================================================

            location_advantages = self.parse_json_field(
                request.data.get(
                    "location_advantages"
                ),
                []
            )

            if len(location_advantages) > 8:

                raise ValueError(
                    "Maximum 8 location advantages are allowed"
                )

            for location_data in location_advantages:

                location_serializer = (
                    AdPropertyLocationAdvantageRequestSerializer(
                        data=location_data
                    )
                )

                if not location_serializer.is_valid():

                    return Response(
                        {
                            "success": False,
                            "section": "location_advantages",
                            "errors": location_serializer.errors
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )

                location_serializer.save(
                    property=property_obj
                )

            # ====================================================
            # HIGHLIGHTS
            # ====================================================


            highlights_raw = request.data.get("highlights")

            print("HIGHLIGHTS RAW:", highlights_raw)

            highlights = self.parse_json_field(
                highlights_raw,
                []
            )

            print("HIGHLIGHTS PARSED:", highlights)

            if not isinstance(highlights, list):
                raise ValueError("highlights must be a JSON array")

            for highlight_index, highlight_data in enumerate(highlights):

                if isinstance(highlight_data, str):
                    highlight_data = {
                        "name": highlight_data
                    }

                if not isinstance(highlight_data, dict):
                    raise ValueError(
                        f"Invalid highlight at index {highlight_index}"
                    )

                highlight_serializer = AdPropertyHighlightRequestSerializer(
                    data=highlight_data
                )

                if not highlight_serializer.is_valid():
                    return Response(
                        {
                            "success": False,
                            "section": f"highlights[{highlight_index}]",
                            "errors": highlight_serializer.errors,
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                highlight_serializer.save(
                    property=property_obj
                )

            # ====================================================
            # AMENITIES
            # ====================================================

            # amenities = self.parse_json_field(
            #     request.data.get(
            #         "amenities"
            #     ),
            #     []
            # )

            # for amenity_data in amenities:

            #     if isinstance(
            #         amenity_data,
            #         str
            #     ):

            #         amenity_data = {
            #             "name": amenity_data
            #         }

            #     amenity_serializer = (
            #         AdPropertyAmenityRequestSerializer(
            #             data=amenity_data
            #         )
            #     )

            #     if not amenity_serializer.is_valid():

            #         return Response(
            #             {
            #                 "success": False,
            #                 "section": "amenities",
            #                 "errors": amenity_serializer.errors
            #             },
            #             status=status.HTTP_400_BAD_REQUEST
            #         )

            #     amenity_serializer.save(
            #         property=property_obj
            #     )

            # ====================================================
            # AMENITIES
            # ====================================================

            amenities_raw = request.data.get("amenities")

            print("AMENITIES RAW:", amenities_raw)

            amenities = self.parse_json_field(
                amenities_raw,
                []
            )

            print("AMENITIES PARSED:", amenities)

            if not isinstance(amenities, list):
                raise ValueError("amenities must be a JSON array")

            for amenity_index, amenity_data in enumerate(amenities):

                if isinstance(amenity_data, str):
                    amenity_data = {
                        "name": amenity_data
                    }

                if not isinstance(amenity_data, dict):
                    raise ValueError(
                        f"Invalid amenity at index {amenity_index}"
                    )

                amenity_serializer = AdPropertyAmenityRequestSerializer(
                    data=amenity_data
                )

                if not amenity_serializer.is_valid():
                    return Response(
                        {
                            "success": False,
                            "section": f"amenities[{amenity_index}]",
                            "errors": amenity_serializer.errors,
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                amenity_serializer.save(
                    property=property_obj
                )







            # ====================================================
            # SPECIFICATIONS
            # ====================================================

            specifications = self.parse_json_field(
                request.data.get(
                    "specifications"
                ),
                []
            )

            for specification_data in specifications:

                specification_serializer = (
                    AdPropertySpecificationRequestSerializer(
                        data=specification_data
                    )
                )

                if not specification_serializer.is_valid():

                    return Response(
                        {
                            "success": False,
                            "section": "specifications",
                            "errors": specification_serializer.errors
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )

                specification_serializer.save(
                    property=property_obj
                )

            # ====================================================
            # BROCHURES
            # ====================================================

            brochure_titles = request.data.getlist(
                "brochure_titles"
            )

            brochure_files = request.FILES.getlist(
                "brochures"
            )

            for index, document in enumerate(
                brochure_files
            ):

                title = (
                    brochure_titles[index]
                    if index < len(brochure_titles)
                    else f"Brochure {index + 1}"
                )

                AdPropertyBrochure.objects.create(
                    property=property_obj,
                    title=title,
                    document=document
                )

            # ====================================================
            # FINAL QUERY
            # ====================================================

            property_obj = (
                AdProperty.objects
                .select_related(
                    "user_id",
                    "category_id"
                )
                .prefetch_related(
                    "hero_images",
                    "configurations__floor_plan_images",
                    "location_advantages",
                    "property_highlights",
                    "property_amenities",
                    "specifications",
                    "brochures",
                )
                .get(
                    property_id=property_obj.property_id
                )
            )

            response_serializer = (
                AdPropertySerializer(
                    property_obj,
                    context={"request": request}
                )
            )

            return Response(
                {
                    "success": True,
                    "message": (
                        "Property and all details "
                        "created successfully"
                    ),
                    "data": response_serializer.data
                },
                status=status.HTTP_201_CREATED
            )

        except ValueError as e:

            return Response(
                {
                    "success": False,
                    "message": str(e)
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        except Exception as e:

            return Response(
                {
                    "success": False,
                    "message": str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )




@method_decorator(csrf_exempt, name="dispatch")
class AdPropertyCombinedDetailAPIView(APIView):

    parser_classes = [
        MultiPartParser,
        FormParser,
        JSONParser,
    ]

    def parse_json_field(self, value, default):
        if value is None:
            return default

        if isinstance(value, (dict, list)):
            return value

        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                raise ValueError("Invalid JSON format")

        return default



    # ============================================================
    # GET
    # ============================================================

    @extend_schema(
        responses=AdPropertySerializer
    )
    def get(self, request, pk):

        try:

            property_obj = (
                AdProperty.objects
                .select_related(
                    "user_id",
                    "category_id"
                )
                .prefetch_related(
                    "hero_images",
                    "configurations__floor_plan_images",
                    "location_advantages",
                    "property_highlights",
                    "property_amenities",
                    "specifications",
                    "brochures",
                )
                .get(
                    property_id=pk
                )
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = AdPropertySerializer(
            property_obj,
            context={"request": request}
        )

        return Response(
            {
                "success": True,
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )


    @extend_schema(
        request=AdPropertyCombinedUpdateRequestSerializer,
        responses=AdPropertySerializer
    )
    @transaction.atomic
    def put(self, request, pk):
        try:
            property_obj = AdProperty.objects.get(property_id=pk)

            def value(key, default):
                return self.parse_json_field(request.data.get(key), default)

            def get_data_list(key):
                if hasattr(request.data, "getlist"):
                    return request.data.getlist(key)

                result = request.data.get(key, [])

                if result is None:
                    return []

                return result if isinstance(result, list) else [result]

            def clean(serializer_class, data):
                fields = serializer_class().fields
                return {
                    key: item for key, item in data.items()
                    if key in fields and not fields[key].read_only
                }

            def save(serializer, section):
                if not serializer.is_valid():
                    raise ValueError(json.dumps({
                        "section": section,
                        "errors": serializer.errors,
                    }, default=str))
                return serializer.save()

            def id_list(key):
                result = value(key, [])
                if not isinstance(result, list):
                    raise ValueError(f"{key} must be an array")
                return result

            def remove_file(field):
                if field:
                    field.delete(save=False)

            def create_floor_plans(configuration, item, prefix):
                plans = []
                nested = item.get("new_floor_plan_images", [])
                if not isinstance(nested, list):
                    raise ValueError(f"{prefix} new_floor_plan_images must be an array")
                for plan in nested:
                    image = plan.get("image") if isinstance(plan, dict) else None
                    plan_type = plan.get("plan_type") if isinstance(plan, dict) else None
                    if plan_type in ("2D", "3D") and hasattr(image, "read"):
                        plans.append((plan_type, image))
                for plan_type, suffix in (("2D", "2d"), ("3D", "3d")):
                    image = request.FILES.get(f"{prefix}_{suffix}")
                    if image:
                        plans.append((plan_type, image))
                for plan_type, image in plans:
                    if AdPropertyFloorPlanImage.objects.filter(
                        configuration=configuration, plan_type=plan_type
                    ).exists():
                        raise ValueError(f"{prefix} already has a {plan_type} floor plan")
                    AdPropertyFloorPlanImage.objects.create(
                        configuration=configuration,
                        plan_type=plan_type,
                        image=image,
                    )

            def update_children(key, model, serializer_class):
                for item in value(key, []):
                    if not isinstance(item, dict) or not item.get("id"):
                        raise ValueError(f"{key} items require an id")
                    child = model.objects.get(
                        id=item["id"], property=property_obj
                    )
                    serializer = serializer_class(
                        child, data=clean(serializer_class, item), partial=True
                    )
                    save(serializer, key)

            # Update parent fields only; response fields and operation fields
            # must never be passed to the parent serializer.
            operation_fields = {
                "new_hero_images", "deleted_images_id", "builder_details",
                "new_configurations", "updated_configurations", "deleted_configurations",
                "new_location_advantages", "updated_location_advantages",
                "deleted_location_advantages", "new_property_highlights",
                "updated_property_highlights", "deleted_property_highlights",
                "new_property_amenities", "updated_property_amenities",
                "deleted_property_amenities", "new_specifications",
                "updated_specifications", "deleted_specifications", "new_brochures",
                "updated_brochures", "deleted_brochures",
            }
            parent_fields = {
                name for name, field in AdPropertySerializer().fields.items()
                if not field.read_only and name != "property_id"
            }
            parent_data = {
                name: request.data.get(name)
                for name in parent_fields - operation_fields
                if name in request.data
            }

            # FIX: Handle empty possession_date
            # if parent_data.get("possession_date") == "":
            #     parent_data["possession_date"] = None
            # Handle empty possession_date
            raw_date = request.data.get("possession_date")

            if raw_date is not None and not str(raw_date).strip():
                parent_data["possession_date"] = None

            if "displaying_pannels" in parent_data:
                parent_data["displaying_pannels"] = value("displaying_pannels", [])
            if "priority" in parent_data:
                parent_data["priority"] = request.data.get("priority")
            parent_serializer = AdPropertySerializer(
                property_obj, data=parent_data, partial=True
            )
            save(parent_serializer, "property")

            for image_id in id_list("deleted_images_id"):
                image = AdProperty_images.objects.get(
                    id=image_id, property=property_obj
                )
                remove_file(image.image)
                image.delete()

            hero_files = request.FILES.getlist("new_hero_images")
            hero_orders = get_data_list("new_hero_image_orders")
            used_orders = set(property_obj.hero_images.values_list("order", flat=True))
            for index, image_file in enumerate(hero_files):
                requested = hero_orders[index] if index < len(hero_orders) else None
                order = int(requested) if str(requested).isdigit() else 1
                while order in used_orders:
                    order += 1
                AdProperty_images.objects.create(
                    property=property_obj, image=image_file, order=order
                )
                used_orders.add(order)
            if property_obj.hero_images.count() > 5:
                raise ValueError("Maximum 5 hero images are allowed")

            builder_data = value("builder_details", None)
            if builder_data is not None:
                if not isinstance(builder_data, dict):
                    raise ValueError("builder_details must be an object")
                builder = AdPropertyBuilderDetails.objects.filter(
                    property=property_obj
                ).first()
                if builder:
                    serializer = AdPropertyBuilderDetailsRequestSerializer(
                        builder, data=clean(
                            AdPropertyBuilderDetailsRequestSerializer, builder_data
                        ), partial=True
                    )
                    save(serializer, "builder_details")
                else:
                    serializer = AdPropertyBuilderDetailsRequestSerializer(
                        data=clean(
                            AdPropertyBuilderDetailsRequestSerializer, builder_data
                        )
                    )
                    save_with_parent = lambda: serializer.save(property=property_obj)
                    if not serializer.is_valid():
                        raise ValueError(json.dumps({
                            "section": "builder_details",
                            "errors": serializer.errors,
                        }, default=str))
                    save_with_parent()

            for configuration_id in id_list("deleted_configurations"):
                configuration = AdPropertyConfiguration.objects.get(
                    id=configuration_id, property=property_obj
                )
                for plan in configuration.floor_plan_images.all():
                    remove_file(plan.image)
                configuration.delete()

            for index, item in enumerate(value("new_configurations", [])):
                if not isinstance(item, dict):
                    raise ValueError("new_configurations items must be objects")
                serializer = AdPropertyConfigurationRequestSerializer(
                    data=clean(AdPropertyConfigurationRequestSerializer, item)
                )
                if not serializer.is_valid():
                    raise ValueError(json.dumps({
                        "section": f"new_configurations[{index}]",
                        "errors": serializer.errors,
                    }, default=str))
                configuration = serializer.save(property=property_obj)
                create_floor_plans(configuration, item, f"new_configuration_{index}")

            for index, item in enumerate(value("updated_configurations", [])):
                if not isinstance(item, dict) or not item.get("id"):
                    raise ValueError("updated_configurations items require an id")
                configuration = AdPropertyConfiguration.objects.get(
                    id=item["id"], property=property_obj
                )
                for plan_id in item.get("deleted_floor_plan_images", []):
                    plan = AdPropertyFloorPlanImage.objects.get(
                        id=plan_id, configuration=configuration
                    )
                    remove_file(plan.image)
                    plan.delete()
                serializer = AdPropertyConfigurationRequestSerializer(
                    configuration,
                    data=clean(AdPropertyConfigurationRequestSerializer, item),
                    partial=True,
                )
                save(serializer, f"updated_configurations[{index}]")
                create_floor_plans(
                    configuration, item, f"updated_configuration_{index}"
                )

            child_sets = (
                ("location_advantages", AdPropertyLocationAdvantage, AdPropertyLocationAdvantageRequestSerializer),
                ("property_highlights", AdPropertyHighlight, AdPropertyHighlightRequestSerializer),
                ("property_amenities", AdPropertyAmenity, AdPropertyAmenityRequestSerializer),
                ("specifications", AdPropertySpecification, AdPropertySpecificationRequestSerializer),
            )
            for name, model, serializer_class in child_sets:
                for child_id in id_list(f"deleted_{name}"):
                    model.objects.get(id=child_id, property=property_obj).delete()
                update_children(f"updated_{name}", model, serializer_class)
                for item in value(f"new_{name}", []):
                    if not isinstance(item, dict):
                        raise ValueError(f"new_{name} items must be objects")
                    serializer = serializer_class(
                        data=clean(serializer_class, item)
                    )
                    if not serializer.is_valid():
                        raise ValueError(json.dumps({
                            "section": f"new_{name}",
                            "errors": serializer.errors,
                        }, default=str))
                    serializer.save(property=property_obj)

            for brochure_id in id_list("deleted_brochures"):
                brochure = AdPropertyBrochure.objects.get(
                    id=brochure_id, property=property_obj
                )
                remove_file(brochure.document)
                brochure.delete()
            for item in value("updated_brochures", []):
                brochure = AdPropertyBrochure.objects.get(
                    id=item["id"], property=property_obj
                )
                brochure.title = item.get("title", brochure.title)
                brochure.save(update_fields=["title"])
            brochure_files = request.FILES.getlist("new_brochures")
            if not brochure_files:
                brochure_files = request.FILES.getlist("brochures")
            brochure_titles = get_data_list("brochure_titles")
            for index, document in enumerate(brochure_files):
                AdPropertyBrochure.objects.create(
                    property=property_obj,
                    title=brochure_titles[index] if index < len(brochure_titles) else f"Brochure {index + 1}",
                    document=document,
                )

            property_obj = AdProperty.objects.select_related(
                "user_id", "category_id"
            ).prefetch_related(
                "hero_images", "configurations__floor_plan_images",
                "location_advantages", "property_highlights",
                "property_amenities", "specifications", "brochures",
            ).get(property_id=pk)
            return Response({
                "success": True,
                "message": "Property and all details updated successfully",
                "data": AdPropertySerializer(
                    property_obj, context={"request": request}
                ).data,
            }, status=status.HTTP_200_OK)

        except AdProperty.DoesNotExist:
            return Response(
                {"success": False, "message": "Property not found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        except (AdProperty_images.DoesNotExist,
                AdPropertyBuilderDetails.DoesNotExist,
                AdPropertyConfiguration.DoesNotExist,
                AdPropertyFloorPlanImage.DoesNotExist,
                AdPropertyLocationAdvantage.DoesNotExist,
                AdPropertyHighlight.DoesNotExist,
                AdPropertyAmenity.DoesNotExist,
                AdPropertySpecification.DoesNotExist,
                AdPropertyBrochure.DoesNotExist):
            return Response(
                {"success": False, "message": "Child record not found for this property"},
                status=status.HTTP_404_NOT_FOUND,
            )
        except ValueError as exc:
            try:
                details = json.loads(str(exc))
                return Response(
                    {"success": False, **details},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            except json.JSONDecodeError:
                return Response(
                    {"success": False, "message": str(exc)},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        except Exception as exc:
            return Response(
                {"success": False, "message": str(exc)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


    # ============================================================
    # DELETE WHOLE PROPERTY
    # ============================================================

    @extend_schema(
        responses=None
    )
    @transaction.atomic
    def delete(self, request, pk):

        try:

            property_obj = AdProperty.objects.get(
                property_id=pk
            )

        except AdProperty.DoesNotExist:

            return Response(
                {
                    "success": False,
                    "message": "Property not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        property_obj.delete()

        return Response(
            {
                "success": True,
                "message": (
                    "Property and all related details "
                    "deleted successfully"
                )
            },
            status=status.HTTP_200_OK
        )




import random

from faker import Faker

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny

from users.models import User

from .models import (
    Property_Cat,
    AdProperty,
    AdProperty_images,
    AdPropertyBuilderDetails,
    AdPropertyConfiguration,
    AdPropertyFloorPlanImage,
    AdPropertyLocationAdvantage,
    AdPropertyHighlight,
    AdPropertyAmenity,
    AdPropertySpecification,
    AdPropertyBrochure,
)


class GenerateAdPropertyDummyDataAPIView(APIView):

    permission_classes = [AllowAny]

    def post(self, request):

        # ============================================================
        # SETTINGS
        # ============================================================

        try:
            total_records = int(
                request.data.get("total_records", 100000)
            )

            chunk_size = int(
                request.data.get("chunk_size", 5000)
            )

        except (TypeError, ValueError):
            return Response(
                {
                    "success": False,
                    "message": (
                        "total_records and chunk_size "
                        "must be valid integers."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if total_records <= 0:
            return Response(
                {
                    "success": False,
                    "message": (
                        "total_records must be greater than 0."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if chunk_size <= 0:
            return Response(
                {
                    "success": False,
                    "message": (
                        "chunk_size must be greater than 0."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        fake = Faker("en_IN")

        # ============================================================
        # GET VALID USERS
        #
        # Only existing users:
        # 3000 <= user_id <= 300000
        # ============================================================

        user_ids = list(
            User.objects.filter(
                user_id__gte=3000,
                user_id__lte=300000,
            ).values_list(
                "user_id",
                flat=True,
            )
        )

        if not user_ids:
            return Response(
                {
                    "success": False,
                    "message": (
                        "No User records found between "
                        "user_id 3000 and 300000."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ============================================================
        # GET VALID CATEGORIES
        #
        # Only existing categories:
        # 1 <= category_id <= 10
        # ============================================================

        category_ids = list(
            Property_Cat.objects.filter(
                category_id__gte=1,
                category_id__lte=10,
            ).values_list(
                "category_id",
                flat=True,
            )
        )

        if not category_ids:
            return Response(
                {
                    "success": False,
                    "message": (
                        "No Property_Cat records found between "
                        "category_id 1 and 10."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ============================================================
        # STATIC RANDOM VALUES
        # ============================================================

        display_panels_options = [
            ["buyer"],
            ["seller"],
            ["agent"],
            ["tenant"],
            ["landlord"],
            ["buyer", "seller"],
            ["buyer", "agent"],
            ["seller", "agent"],
            ["buyer", "tenant"],
            ["seller", "tenant"],
            ["agent", "landlord"],
            ["buyer", "seller", "agent"],
            [
                "buyer",
                "seller",
                "agent",
                "tenant",
                "landlord",
            ],
        ]

        priority_options = ["Low", "Medium", "High",]

        cities = [
            "Hyderabad",
            "Secunderabad",
            "Warangal",
            "Vijayawada",
            "Visakhapatnam",
            "Guntur",
            "Tirupati",
            "Bengaluru",
            "Chennai",
            "Pune",
        ]

        property_types = [
            "Apartment",
            "Independent House",
            "Villa",
            "Residential Plot",
            "Commercial Property",
            "Office Space",
        ]

        transaction_types = [
            "sell",
            "rent",
            "lease",
        ]

        posted_by_values = [
            "Owner",
            "Builder",
            "Agent",
        ]

        facing_values = [
            "East",
            "West",
            "North",
            "South",
            "North-East",
        ]

        parking_values = [
            "Covered",
            "Open",
            "2 Car Parking",
            "No Parking",
        ]

        amenity_names = [
            "Swimming Pool",
            "Gym",
            "Children Play Area",
            "Club House",
            "24/7 Security",
            "Power Backup",
            "Indoor Games",
            "Yoga Room",
        ]

        highlight_names = [
            "Prime Location",
            "Near Metro",
            "Gated Community",
            "Ready to Move",
            "Premium Construction",
            "Excellent Connectivity",
            "Low Density Project",
            "Green Surroundings",
        ]

        location_places = [
            "Metro Station",
            "School",
            "Hospital",
            "Shopping Mall",
            "Airport",
            "Bus Stop",
            "Railway Station",
            "IT Park",
        ]

        # ============================================================
        # COUNTERS
        # ============================================================

        created_properties = 0

        created_counts = {
            "AdProperty": 0,
            "AdProperty_images": 0,
            "AdPropertyBuilderDetails": 0,
            "AdPropertyConfiguration": 0,
            "AdPropertyFloorPlanImage": 0,
            "AdPropertyLocationAdvantage": 0,
            "AdPropertyHighlight": 0,
            "AdPropertyAmenity": 0,
            "AdPropertySpecification": 0,
            "AdPropertyBrochure": 0,
        }

        started_at = timezone.now()

        # ============================================================
        # GET CURRENT MAXIMUM IDS ONCE
        #
        # We manually assign IDs because this DB backend is not
        # returning generated primary keys after bulk_create().
        # ============================================================

        max_property_id = (
            AdProperty.objects.aggregate(
                max_id=Max("property_id")
            )["max_id"]
            or 0
        )

        max_configuration_id = (
            AdPropertyConfiguration.objects.aggregate(
                max_id=Max("id")
            )["max_id"]
            or 0
        )

        next_property_id = max_property_id + 1
        next_configuration_id = max_configuration_id + 1

        try:

            # ========================================================
            # PROCESS DATA CHUNK BY CHUNK
            # ========================================================

            while created_properties < total_records:

                current_chunk_size = min(
                    chunk_size,
                    total_records - created_properties,
                )

                properties = []

                # ====================================================
                # PREPARE MAIN AD PROPERTY RECORDS
                # ====================================================

                for i in range(current_chunk_size):

                    property_id = next_property_id
                    next_property_id += 1

                    global_index = (
                        created_properties
                        + i
                        + 1
                    )

                    city = random.choice(
                        cities
                    )

                    min_budget = (
                        random.randint(
                            10,
                            80,
                        )
                        * 100000
                    )

                    max_budget = (
                        min_budget
                        + random.randint(
                            5,
                            100,
                        )
                        * 100000
                    )

                    min_acres = round(
                        random.uniform(
                            0.05,
                            1.0,
                        ),
                        2,
                    )

                    max_acres = round(
                        random.uniform(
                            max(
                                min_acres + 0.1,
                                1.1,
                            ),
                            5.0,
                        ),
                        2,
                    )

                    now = timezone.now()

                    property_obj = AdProperty(

                        # =============================================
                        # Explicit Primary Key
                        # =============================================

                        property_id=property_id,

                        # =============================================
                        # USER / CATEGORY
                        # =============================================

                        user_id_id=random.choice(
                            user_ids
                        ),

                        category_id_id=random.choice(
                            category_ids
                        ),

                        # =============================================
                        # CONTACT
                        # =============================================

                        mobile_no=fake.msisdn()[:10],

                        admin_mobile=fake.msisdn()[:10],

                        Admin_status=random.choice(
                            [
                                "Pending",
                                "Approved",
                            ]
                        ),

                        # =============================================
                        # PROPERTY DETAILS
                        # =============================================

                        property_name=(
                            f"{fake.last_name()} "
                            f"Residency {global_index}"
                        )[:150],

                        property_type=random.choice(
                            property_types
                        ),

                        type=random.choice(
                            transaction_types
                        ),

                        address=fake.address()[:500],

                        city=city,

                        location=(
                            f"{fake.street_name()}, "
                            f"{city}"
                        )[:200],

                        landmark=(
                            f"Near {fake.company()}"
                        )[:200],

                        lat=str(
                            round(
                                random.uniform(
                                    8.0,
                                    35.0,
                                ),
                                6,
                            )
                        ),

                        long=str(
                            round(
                                random.uniform(
                                    68.0,
                                    97.0,
                                ),
                                6,
                            )
                        ),

                        possession_date=(
                            fake.date_between(
                                start_date="today",
                                end_date="+3y",
                            )
                        ),

                        # =============================================
                        # DESCRIPTION
                        # =============================================

                        description=(
                            fake.paragraph(
                                nb_sentences=3
                            )[:2000]
                        ),

                        tags=(
                            "Luxury,"
                            "Residential,"
                            "Prime Location,"
                            "Investment"
                        ),

                        # =============================================
                        # BUDGET
                        # =============================================

                        min_budget=min_budget,

                        max_budget=max_budget,

                        # =============================================
                        # LAND / AREA
                        # =============================================

                        min_acres=min_acres,

                        max_acres=max_acres,

                        ratio=random.choice(
                            [
                                "1:1",
                                "1:1.5",
                                "1:2",
                            ]
                        ),

                        floor=random.randint(
                            1,
                            20,
                        ),

                        roadwidth=random.choice(
                            [
                                20,
                                30,
                                40,
                                60,
                                80,
                                100,
                            ]
                        ),

                        site_area=random.randint(
                            500,
                            10000,
                        ),

                        length=random.randint(
                            20,
                            200,
                        ),

                        width=random.randint(
                            20,
                            150,
                        ),

                        units="Sq.Ft",

                        buildup_area=random.randint(
                            500,
                            5000,
                        ),

                        # =============================================
                        # GENERAL
                        # =============================================

                        posted_by=random.choice(
                            posted_by_values
                        ),

                        price=(
                            random.randint(
                                10,
                                500,
                            )
                            * 100000
                        ),

                        nearby=random.choice(
                            location_places
                        ),

                        no_of_floors=random.randint(
                            1,
                            30,
                        ),

                        rooms_count=random.randint(
                            1,
                            10,
                        ),

                        duplex_bedrooms=random.randint(
                            0,
                            5,
                        ),

                        bedrooms_count=random.randint(
                            1,
                            6,
                        ),

                        bathrooms_count=random.randint(
                            1,
                            6,
                        ),

                        shop_count=random.randint(
                            0,
                            5,
                        ),

                        house_count=random.randint(
                            1,
                            20,
                        ),

                        # =============================================
                        # FEATURES
                        # =============================================

                        facing=random.choice(
                            facing_values
                        ),

                        balcony=str(
                            random.randint(
                                0,
                                4,
                            )
                        ),

                        power_backup=random.choice(
                            [
                                "Yes",
                                "No",
                            ]
                        ),

                        gated_security=random.choice(
                            [
                                "Yes",
                                "No",
                            ]
                        ),

                        borewell=random.choice(
                            [
                                "Available",
                                "Not Available",
                            ]
                        ),

                        parking=random.choice(
                            parking_values
                        ),

                        lift=random.choice(
                            [
                                "Available",
                                "Not Available",
                            ]
                        ),

                        advance_payment=random.randint(
                            50000,
                            500000,
                        ),

                        # =============================================
                        # STATUS / AD DATES
                        # =============================================

                        status=True,

                        adstart_date=now,

                        adend_date=(
                            now
                            + timezone.timedelta(
                                days=random.randint(
                                    30,
                                    180,
                                )
                            )
                        ),

                        displaying_pannels=random.choice(
                            display_panels_options
                        ),

                        priority=random.choice(
                            priority_options
                        ),

                        radius_distance=str(
                            random.randint(
                                1,
                                50,
                            )
                        ),

                        radius_distance_units="km",
                    )

                    properties.append(
                        property_obj
                    )

                # ====================================================
                # ALL CHILD ARRAYS
                # ====================================================

                hero_images = []

                builder_details = []

                configurations = []

                floor_plan_images = []

                location_advantages = []

                highlights = []

                amenities = []

                specifications = []

                brochures = []

                # ====================================================
                # PREPARE CHILD RECORDS
                # ====================================================

                for prop in properties:

                    property_id = (
                        prop.property_id
                    )

                    # =================================================
                    # HERO IMAGES
                    #
                    # 2 records/property
                    # =================================================

                    hero_images.extend(
                        [
                            AdProperty_images(
                                property_id=property_id,

                                image=(
                                    "media/"
                                    "AdProperty_hero_images/"
                                    f"dummy_"
                                    f"{property_id}_1.jpg"
                                ),

                                order=1,
                            ),

                            AdProperty_images(
                                property_id=property_id,

                                image=(
                                    "media/"
                                    "AdProperty_hero_images/"
                                    f"dummy_"
                                    f"{property_id}_2.jpg"
                                ),

                                order=2,
                            ),
                        ]
                    )

                    # =================================================
                    # BUILDER DETAILS
                    #
                    # Only 1 record/property because it is OneToOne
                    # =================================================

                    builder_details.append(
                        AdPropertyBuilderDetails(

                            property_id=property_id,

                            builder_name=(
                                f"{fake.company()} "
                                f"Builders"
                            )[:200],

                            city=prop.city,

                            projects_completed=(
                                random.randint(
                                    1,
                                    100,
                                )
                            ),

                            ongoing_projects=(
                                random.randint(
                                    1,
                                    20,
                                )
                            ),
                        )
                    )

                    # =================================================
                    # CONFIGURATION 1 - 1BHK
                    # =================================================

                    config1_id = (
                        next_configuration_id
                    )

                    next_configuration_id += 1

                    config1 = (
                        AdPropertyConfiguration(

                            id=config1_id,

                            property_id=property_id,

                            bhk_type="1BHK",

                            carpet_area=(
                                random.randint(
                                    450,
                                    900,
                                )
                            ),

                            built_up_area=(
                                random.randint(
                                    700,
                                    1200,
                                )
                            ),

                            super_built_up_area=(
                                random.randint(
                                    900,
                                    1500,
                                )
                            ),

                            price=(
                                random.randint(
                                    20,
                                    80,
                                )
                                * 100000
                            ),

                            facing=random.choice(
                                facing_values
                            ),

                            bathrooms=(
                                random.randint(
                                    1,
                                    2,
                                )
                            ),

                            balcony=(
                                random.randint(
                                    0,
                                    2,
                                )
                            ),

                            parking=random.choice(
                                parking_values
                            ),
                        )
                    )

                    # =================================================
                    # CONFIGURATION 2 - 2BHK
                    # =================================================

                    config2_id = (
                        next_configuration_id
                    )

                    next_configuration_id += 1

                    config2 = (
                        AdPropertyConfiguration(

                            id=config2_id,

                            property_id=property_id,

                            bhk_type="2BHK",

                            carpet_area=(
                                random.randint(
                                    800,
                                    1300,
                                )
                            ),

                            built_up_area=(
                                random.randint(
                                    1000,
                                    1600,
                                )
                            ),

                            super_built_up_area=(
                                random.randint(
                                    1200,
                                    1900,
                                )
                            ),

                            price=(
                                random.randint(
                                    40,
                                    120,
                                )
                                * 100000
                            ),

                            facing=random.choice(
                                facing_values
                            ),

                            bathrooms=(
                                random.randint(
                                    2,
                                    3,
                                )
                            ),

                            balcony=(
                                random.randint(
                                    1,
                                    3,
                                )
                            ),

                            parking=random.choice(
                                parking_values
                            ),
                        )
                    )

                    configurations.extend(
                        [
                            config1,
                            config2,
                        ]
                    )

                    # =================================================
                    # FLOOR PLAN IMAGES
                    #
                    # At least 2 records/property:
                    #
                    # 1BHK -> 2D
                    # 2BHK -> 3D
                    #
                    # Explicit configuration IDs are already known.
                    # =================================================

                    floor_plan_images.extend(
                        [
                            AdPropertyFloorPlanImage(

                                configuration_id=(
                                    config1_id
                                ),

                                plan_type="2D",

                                image=(
                                    "media/"
                                    "AdProperty_floor_plans/"
                                    f"floor_"
                                    f"{config1_id}_2D.jpg"
                                ),
                            ),

                            AdPropertyFloorPlanImage(

                                configuration_id=(
                                    config2_id
                                ),

                                plan_type="3D",

                                image=(
                                    "media/"
                                    "AdProperty_floor_plans/"
                                    f"floor_"
                                    f"{config2_id}_3D.jpg"
                                ),
                            ),
                        ]
                    )

                    # =================================================
                    # LOCATION ADVANTAGES
                    #
                    # 2 records/property
                    # =================================================

                    place1, place2 = random.sample(
                        location_places,
                        2,
                    )

                    location_advantages.extend(
                        [
                            AdPropertyLocationAdvantage(

                                property_id=property_id,

                                place_name=place1,

                                distance=(
                                    f"""{round(
                                        random.uniform(
                                            0.5,
                                            5,
                                        ),
                                        1,
                                    )} km"""
                                ),

                                travel_time=(
                                    f"""{random.randint(
                                        5,
                                        20,
                                    )} min"""
                                ),

                                order=1,
                            ),

                            AdPropertyLocationAdvantage(

                                property_id=property_id,

                                place_name=place2,

                                distance=(
                                    f"""{round(
                                        random.uniform(
                                            1,
                                            10,
                                        ),
                                        1,
                                    )} km"""
                                ),

                                travel_time=(
                                    f"""{random.randint(
                                        10,
                                        40,
                                    )} min"""
                                ),

                                order=2,
                            ),
                        ]
                    )

                    # =================================================
                    # HIGHLIGHTS
                    #
                    # 2 records/property
                    # =================================================

                    (
                        highlight1,
                        highlight2,
                    ) = random.sample(
                        highlight_names,
                        2,
                    )

                    highlights.extend(
                        [
                            AdPropertyHighlight(

                                property_id=property_id,

                                name=highlight1,

                                order=1,

                                is_active=True,
                            ),

                            AdPropertyHighlight(

                                property_id=property_id,

                                name=highlight2,

                                order=2,

                                is_active=True,
                            ),
                        ]
                    )

                    # =================================================
                    # AMENITIES
                    #
                    # 2 records/property
                    # =================================================

                    (
                        amenity1,
                        amenity2,
                    ) = random.sample(
                        amenity_names,
                        2,
                    )

                    amenities.extend(
                        [
                            AdPropertyAmenity(

                                property_id=property_id,

                                name=amenity1,

                                order=1,

                                is_active=True,
                            ),

                            AdPropertyAmenity(

                                property_id=property_id,

                                name=amenity2,

                                order=2,

                                is_active=True,
                            ),
                        ]
                    )

                    # =================================================
                    # SPECIFICATIONS
                    #
                    # 2 records/property
                    # =================================================

                    specifications.extend(
                        [
                            AdPropertySpecification(

                                property_id=property_id,

                                name=(
                                    "Construction Type"
                                ),

                                value=random.choice(
                                    [
                                        (
                                            "RCC Framed "
                                            "Structure"
                                        ),
                                        (
                                            "Steel Framed "
                                            "Structure"
                                        ),
                                    ]
                                ),

                                order=1,
                            ),

                            AdPropertySpecification(

                                property_id=property_id,

                                name="Flooring",

                                value=random.choice(
                                    [
                                        "Vitrified Tiles",
                                        "Granite",
                                        "Marble",
                                    ]
                                ),

                                order=2,
                            ),
                        ]
                    )

                    # =================================================
                    # BROCHURES
                    #
                    # 2 records/property
                    #
                    # These are dummy paths.
                    # Physical PDF files are NOT created.
                    # =================================================

                    brochures.extend(
                        [
                            AdPropertyBrochure(

                                property_id=property_id,

                                title=(
                                    "Project Brochure"
                                ),

                                document=(
                                    "media/"
                                    "AdProperty_brochures/"
                                    f"brochure_"
                                    f"{property_id}_1.pdf"
                                ),
                            ),

                            AdPropertyBrochure(

                                property_id=property_id,

                                title="Price Sheet",

                                document=(
                                    "media/"
                                    "AdProperty_brochures/"
                                    f"brochure_"
                                    f"{property_id}_2.pdf"
                                ),
                            ),
                        ]
                    )

                # ====================================================
                # SAVE COMPLETE CHUNK
                # ====================================================

                with transaction.atomic():

                    # ------------------------------------------------
                    # Main properties
                    # ------------------------------------------------

                    AdProperty.objects.bulk_create(
                        properties,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Hero images
                    # ------------------------------------------------

                    AdProperty_images.objects.bulk_create(
                        hero_images,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Builder
                    # ------------------------------------------------

                    AdPropertyBuilderDetails.objects.bulk_create(
                        builder_details,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Configurations
                    #
                    # IDs already manually assigned.
                    # ------------------------------------------------

                    AdPropertyConfiguration.objects.bulk_create(
                        configurations,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Floor plans
                    #
                    # configuration_id already manually known.
                    # ------------------------------------------------

                    AdPropertyFloorPlanImage.objects.bulk_create(
                        floor_plan_images,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Location advantages
                    # ------------------------------------------------

                    AdPropertyLocationAdvantage.objects.bulk_create(
                        location_advantages,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Highlights
                    # ------------------------------------------------

                    AdPropertyHighlight.objects.bulk_create(
                        highlights,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Amenities
                    # ------------------------------------------------

                    AdPropertyAmenity.objects.bulk_create(
                        amenities,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Specifications
                    # ------------------------------------------------

                    AdPropertySpecification.objects.bulk_create(
                        specifications,
                        batch_size=chunk_size,
                    )

                    # ------------------------------------------------
                    # Brochures
                    # ------------------------------------------------

                    AdPropertyBrochure.objects.bulk_create(
                        brochures,
                        batch_size=chunk_size,
                    )

                # ====================================================
                # UPDATE COUNTS AFTER SUCCESSFUL COMMIT
                # ====================================================

                created_properties += len(
                    properties
                )

                created_counts[
                    "AdProperty"
                ] += len(
                    properties
                )

                created_counts[
                    "AdProperty_images"
                ] += len(
                    hero_images
                )

                created_counts[
                    "AdPropertyBuilderDetails"
                ] += len(
                    builder_details
                )

                created_counts[
                    "AdPropertyConfiguration"
                ] += len(
                    configurations
                )

                created_counts[
                    "AdPropertyFloorPlanImage"
                ] += len(
                    floor_plan_images
                )

                created_counts[
                    "AdPropertyLocationAdvantage"
                ] += len(
                    location_advantages
                )

                created_counts[
                    "AdPropertyHighlight"
                ] += len(
                    highlights
                )

                created_counts[
                    "AdPropertyAmenity"
                ] += len(
                    amenities
                )

                created_counts[
                    "AdPropertySpecification"
                ] += len(
                    specifications
                )

                created_counts[
                    "AdPropertyBrochure"
                ] += len(
                    brochures
                )

            # ========================================================
            # COMPLETED
            # ========================================================

            completed_at = timezone.now()

            duration = (
                completed_at
                - started_at
            ).total_seconds()

            total_child_records = sum(
                value
                for key, value
                in created_counts.items()
                if key != "AdProperty"
            )

            total_rows_created = sum(
                created_counts.values()
            )

            return Response(
                {
                    "success": True,

                    "message": (
                        "Dummy AdProperty data "
                        "generated successfully."
                    ),

                    "requested_properties": (
                        total_records
                    ),

                    "chunk_size": (
                        chunk_size
                    ),

                    "property_id_started_from": (
                        max_property_id + 1
                    ),

                    "property_id_ended_at": (
                        next_property_id - 1
                    ),

                    "user_id_range": {
                        "from": 3000,
                        "to": 300000,
                        "available_users": (
                            len(user_ids)
                        ),
                    },

                    "category_id_range": {
                        "from": 1,
                        "to": 10,
                        "available_categories": (
                            len(category_ids)
                        ),
                    },

                    "created": (
                        created_counts
                    ),

                    "total_child_records": (
                        total_child_records
                    ),

                    "total_rows_created": (
                        total_rows_created
                    ),

                    "duration_seconds": round(
                        duration,
                        2,
                    ),
                },
                status=status.HTTP_201_CREATED,
            )

        except Exception as e:

            return Response(
                {
                    "success": False,

                    "message": (
                        "Error while generating "
                        "dummy data."
                    ),

                    "error": str(e),

                    "properties_created_before_error": (
                        created_properties
                    ),

                    "next_property_id": (
                        next_property_id
                    ),

                    "next_configuration_id": (
                        next_configuration_id
                    ),
                },
                status=(
                    status.HTTP_500_INTERNAL_SERVER_ERROR
                ),
            )



class RequestCallbackListCreateAPIView(APIView):

    # ========================================================
    # GET - GET ALL CALLBACK REQUESTS
    # ========================================================

    def get(self, request):

        callbacks = RequestCallback.objects.select_related(
            "property"
        ).all()

        serializer = RequestCallbackSerializer(
            callbacks,
            many=True
        )

        return Response(
            {
                "status": True,
                "message": "Callback requests retrieved successfully",
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ========================================================
    # POST - CREATE CALLBACK REQUEST
    # ========================================================

    def post(self, request):

        serializer = RequestCallbackSerializer(
            data=request.data
        )

        if serializer.is_valid():

            callback = serializer.save()

            return Response(
                {
                    "status": True,
                    "message": "Callback request submitted successfully",
                    "data": RequestCallbackSerializer(
                        callback
                    ).data
                },
                status=status.HTTP_201_CREATED
            )

        return Response(
            {
                "status": False,
                "message": "Validation failed",
                "errors": serializer.errors
            },
            status=status.HTTP_400_BAD_REQUEST
        )


# ============================================================
# REQUEST CALLBACK DETAIL
# GET + PUT + DELETE
# ============================================================

class RequestCallbackDetailAPIView(APIView):

    # ========================================================
    # GET OBJECT
    # ========================================================

    def get_object(self, pk):

        try:
            return RequestCallback.objects.select_related(
                "property"
            ).get(pk=pk)

        except RequestCallback.DoesNotExist:
            return None

    # ========================================================
    # GET - SINGLE CALLBACK REQUEST
    # ========================================================

    def get(self, request, pk):

        callback = self.get_object(pk)

        if callback is None:

            return Response(
                {
                    "status": False,
                    "message": "Callback request not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = RequestCallbackSerializer(
            callback
        )

        return Response(
            {
                "status": True,
                "message": "Callback request retrieved successfully",
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )

    # ========================================================
    # PUT - PARTIAL UPDATE
    # ========================================================

    def put(self, request, pk):

        callback = self.get_object(pk)

        if callback is None:

            return Response(
                {
                    "status": False,
                    "message": "Callback request not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = RequestCallbackSerializer(
            callback,
            data=request.data,
            partial=True
        )

        if serializer.is_valid():

            callback = serializer.save()

            return Response(
                {
                    "status": True,
                    "message": "Callback request updated successfully",
                    "data": RequestCallbackSerializer(
                        callback
                    ).data
                },
                status=status.HTTP_200_OK
            )

        return Response(
            {
                "status": False,
                "message": "Validation failed",
                "errors": serializer.errors
            },
            status=status.HTTP_400_BAD_REQUEST
        )

    # ========================================================
    # DELETE - DELETE CALLBACK REQUEST
    # ========================================================

    def delete(self, request, pk):

        callback = self.get_object(pk)

        if callback is None:

            return Response(
                {
                    "status": False,
                    "message": "Callback request not found"
                },
                status=status.HTTP_404_NOT_FOUND
            )

        callback.delete()

        return Response(
            {
                "status": True,
                "message": "Callback request deleted successfully"
            },
            status=status.HTTP_200_OK
        )






class RequestCallbackGetByUserIdAPIView(APIView):

    # ========================================================
    # GET - GET CALLBACK REQUESTS BY USER ID
    # ========================================================

    def get(self, request, user_id):

        callbacks = RequestCallback.objects.select_related(
            "property",
            "user_id"
        ).filter(
            user_id=user_id
        )

        serializer = RequestCallbackSerializer(
            callbacks,
            many=True
        )

        return Response(
            {
                "status": True,
                "message": "Callback requests retrieved successfully",
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )




class RequestCallbackGetByPropertyIdAPIView(APIView):

    # ========================================================
    # GET - GET CALLBACK REQUESTS BY PROPERTY ID
    # ========================================================

    def get(self, request, property_id):

        callbacks = RequestCallback.objects.select_related(
            "property",
            "user_id"
        ).filter(
            property_id=property_id
        )

        serializer = RequestCallbackSerializer(
            callbacks,
            many=True
        )

        return Response(
            {
                "status": True,
                "message": "Callback requests retrieved successfully",
                "data": serializer.data
            },
            status=status.HTTP_200_OK
        )



class AdPropertyClickAPIView(APIView):

    def post(self, request, property_id):

        click_type = request.data.get("click_type")

        if click_type not in ["total", "call", "request"]:
            return Response(
                {
                    "status": False,
                    "message": "click_type must be total, call, or request."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        if click_type == "total":
            AdProperty.objects.filter(
                property_id=property_id
            ).update(
                total_clicks=F("total_clicks") + 1
            )

        elif click_type == "call":
            AdProperty.objects.filter(
                property_id=property_id
            ).update(
                call_clicks=F("call_clicks") + 1
            )

        elif click_type == "request":
            AdProperty.objects.filter(
                property_id=property_id
            ).update(
                request_clicks=F("request_clicks") + 1
            )

        property_obj = AdProperty.objects.get(
            property_id=property_id
        )

        return Response({
            "status": True,
            "message": f"{click_type}_click recorded successfully.",
            "property_id": property_id,
            "total_clicks": property_obj.total_clicks,
            "call_clicks": property_obj.call_clicks,
            "request_clicks": property_obj.request_clicks
        })




