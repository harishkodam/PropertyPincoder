from rest_framework import serializers
from .models import *
from property.models import *
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.contrib.auth.hashers import make_password


class rolePermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = rolePermission
        fields = '__all__'


class RoleSerializer(serializers.ModelSerializer):
    role_permission = rolePermissionSerializer(many=True, read_only=True)
    class Meta:
        model = Role
        fields = '__all__'


class VendorWorkImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = VendorWorkImage
        fields = '__all__'        

        
class VendorSerializer(serializers.ModelSerializer):
    work_images = VendorWorkImageSerializer(many=True, read_only=True)
    new_work_images = serializers.ListField(child=serializers.ImageField(), write_only=True, required=False)
   
    class Meta:
        model = Vendors
        fields = '__all__'

    def create(self, validated_data):
        new_images = validated_data.pop('new_work_images', [])        
        vendor_instance = Vendors.objects.create(**validated_data)

        for image in new_images:
            VendorWorkImage.objects.create(vendor=vendor_instance, image=image)
        
        return vendor_instance




class best_dealsSerializer(serializers.ModelSerializer):
    class Meta:
        model = best_deals
        fields = '__all__'


class consultant_reqSerializer(serializers.ModelSerializer):
    # User details
    user_first_name = serializers.CharField(source='user_id.first_name', read_only=True)
    user_last_name = serializers.CharField(source='user_id.last_name', read_only=True)
    user_mobile_no = serializers.CharField(source='user_id.mobile_no', read_only=True)
    user_email = serializers.EmailField(source='user_id.email', read_only=True)
    user_username = serializers.CharField(source='user_id.username', read_only=True)

    class Meta:
        model = consultant_req
        fields = '__all__'


class ChatMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChatMessage
        fields = '__all__'



class Enquiry_FormSerializer(serializers.ModelSerializer):
    class Meta:
        model = Enquiry_Form
        fields = '__all__'



class MultiPropertyValidationMixin:
    def validate(self, attrs):
        attrs = super().validate(attrs)
        instance = getattr(self, 'instance', None)
        source = attrs.get('property_source', getattr(instance, 'property_source', 'Property'))
        keys = ('property_id', 'bank_auction_property', 'ad_property')
        values = {k: attrs.get(k, getattr(instance, k, None)) for k in keys}
        selected = {'Property': 'property_id', 'BankAuctionProperty': 'bank_auction_property', 'AdProperty': 'ad_property'}[source]
        if values[selected] is None or any(values[k] is not None for k in keys if k != selected):
            raise serializers.ValidationError({'property_source': 'Supply exactly one matching property foreign key.'})
        return attrs

class user_cartSerializer(MultiPropertyValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = user_cart
        fields = '__all__'



class activity_tblSerializer(MultiPropertyValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = activity_tbl
        fields = '__all__'


class notificationsSerializer(serializers.ModelSerializer):
    class Meta:
        model = notifications
        fields = '__all__'


class sub_userSerializer(serializers.ModelSerializer):
    class Meta:
        model = sub_user
        fields = '__all__'


class UserAddOnSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserAddOn
        fields = '__all__'


class UserFeaturesSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserFeatures
        fields = '__all__'


class Property_imagesSerializer1(serializers.ModelSerializer):
    class Meta:
        model = Property_images
        fields = '__all__'


class PropertySerializer1(serializers.ModelSerializer):
    property_images = Property_imagesSerializer1(many=True, read_only=True)    

    class Meta:
        model = Property
        fields = '__all__'


class TransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Transaction
        fields = '__all__'       



class ResponsePropertyRequestSerializer1(serializers.ModelSerializer):    
    class Meta:
        model = ResponsePropertyRequest
        fields = '__all__'

class PropertyRequestSerializer1(serializers.ModelSerializer): 
    user_req = ResponsePropertyRequestSerializer1(many=True, read_only=True)   
    class Meta:
        model = PropertyRequest
        fields = '__all__'




class loghistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = loghistory
        fields = '__all__'


class iosUsersSerializer(serializers.ModelSerializer):
    class Meta:
        model = iosUsers
        fields = '__all__'


class UserSerializer(serializers.ModelSerializer): 
    distinct_user_types = serializers.SerializerMethodField()
    distinct_property_types = serializers.SerializerMethodField()
    latest_log_history = serializers.SerializerMethodField()
    wishlist_count = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = '__all__'   
        read_only_fields = ['latest_log_history']

    def get_wishlist_count(self, obj):
        return activity_tbl.objects.filter(
            user_id=obj.user_id,
            activity_type='Liked'
        ).count()




    def get_latest_log_history(self, obj):
        latest_history = obj.log_history.order_by('-log_id').first()

        if latest_history:
            return loghistorySerializer(latest_history).data

        return None

    def get_distinct_user_types(self, obj):
        user_types = set()
        
        # 1. From User model itself
        # if obj.user_type:
        #     user_types.add(obj.user_type)
            
        # 2. From UserFeatures model
        if hasattr(obj, 'user_features'):
            ufs = obj.user_features.values_list('user_type', flat=True).distinct()
            user_types.update([ut for ut in ufs if ut])
            
        return sorted(list(user_types))

    def get_distinct_property_types(self, obj):
        # Collect property types from multiple potential sources
        prop_types = set()
        
        # 1. From Property model
        if hasattr(obj, 'user_properties'):
            pts = obj.user_properties.values_list('property_type', flat=True).distinct()
            ts = obj.user_properties.values_list('type', flat=True).distinct()
            prop_types.update([t for t in pts if t])
            prop_types.update([t for t in ts if t])
            
        # 2. From PropertyRequest (Wanted properties)
        # if hasattr(obj, 'user_prop_req'):
        #     pts = obj.user_prop_req.values_list('property_type', flat=True).distinct()
        #     prop_types.update([t for t in pts if t])
            
        # # 3. From best_deals
        # if hasattr(obj, 'user_best_deals'):
        #     pts = obj.user_best_deals.values_list('property_type', flat=True).distinct()
        #     prop_types.update([t for t in pts if t])
            
        return sorted(list(prop_types))



class UsergetidSerializer(serializers.ModelSerializer): 
    distinct_user_types = serializers.SerializerMethodField()
    distinct_property_types = serializers.SerializerMethodField()
     
    log_history = loghistorySerializer(many=True, read_only=True)
    user_properties = PropertySerializer1(many=True, read_only=True)
    wishlist_count = serializers.SerializerMethodField()


    class Meta:
        model = User
        fields = '__all__'   

    
    def get_wishlist_count(self, obj):
        return activity_tbl.objects.filter(
            user_id=obj.user_id,
            activity_type='Liked'
        ).count()



    def get_distinct_user_types(self, obj):
        user_types = set()
        
        # 1. From User model itself
        # if obj.user_type:
        #     user_types.add(obj.user_type)
            
        # 2. From UserFeatures model
        if hasattr(obj, 'user_features'):
            ufs = obj.user_features.values_list('user_type', flat=True).distinct()
            user_types.update([ut for ut in ufs if ut])
            
        return sorted(list(user_types))

    def get_distinct_property_types(self, obj):
        # Collect property types from multiple potential sources
        prop_types = set()
        
        # 1. From Property model
        if hasattr(obj, 'user_properties'):
            pts = obj.user_properties.values_list('property_type', flat=True).distinct()
            ts = obj.user_properties.values_list('type', flat=True).distinct()
            prop_types.update([t for t in pts if t])
            prop_types.update([t for t in ts if t])
            
        # 2. From PropertyRequest (Wanted properties)
        # if hasattr(obj, 'user_prop_req'):
        #     pts = obj.user_prop_req.values_list('property_type', flat=True).distinct()
        #     prop_types.update([t for t in pts if t])
            
        # # 3. From best_deals
        # if hasattr(obj, 'user_best_deals'):
        #     pts = obj.user_best_deals.values_list('property_type', flat=True).distinct()
        #     prop_types.update([t for t in pts if t])
            
        return sorted(list(prop_types))



class PasswordChangeSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, required=True)



class loginserializer(serializers.Serializer):
    identifier = serializers.CharField()
    password = serializers.CharField(write_only=True)    
    fcm_token = serializers.CharField(write_only=True) 


class forceloginserializer(serializers.Serializer):
    identifier = serializers.CharField()    
    fcm_token = serializers.CharField(write_only=True)  


class logoutserializer(serializers.Serializer):
    user_id = serializers.CharField()           


class sendotpserializer(serializers.Serializer):
    email = serializers.EmailField() 
    mobile_no = serializers.CharField(max_length=15)



class verifyotpserializer(serializers.Serializer):
    email = serializers.EmailField() 
    mobile_no = serializers.CharField(max_length=15)
    otp = serializers.CharField(write_only=True) 



class resetpasswordserializer(serializers.Serializer):
    email = serializers.EmailField() 
    otp = serializers.CharField(write_only=True) 
    password = serializers.CharField(write_only=True) 
    mobile_no = serializers.CharField(max_length=15)


class markAsReadSerializer(serializers.Serializer):
    notification_id = serializers.IntegerField(required=False)
    message_receiver = serializers.CharField(required=False)
    notification_type = serializers.CharField(required=False)




class markAsReadChartSerializer(serializers.Serializer):    
    user_id = serializers.CharField(required=False)
    receiver_id = serializers.CharField(required=False)
    property_id = serializers.CharField(required=False)



class UserGetUserTypeAPIViewSerializer(serializers.Serializer):    
    user_type = serializers.CharField(required=False)





class UpdateFreePlanTrialDaysSerializer(serializers.Serializer):
    trial_days = serializers.IntegerField(min_value=0, required=False, allow_null=True, help_text='Number of trial days for Free plans (optional, set to None to clear)')
    plan_ids = serializers.ListField(
        child=serializers.IntegerField(),
        help_text="List of subAdminplans IDs to update"
    )





class DeactivateFreePlansSerializer(serializers.Serializer):
    user_ids = serializers.ListField(
        child=serializers.IntegerField(),
        help_text="List of user IDs to deactivate free plans for"
    )

