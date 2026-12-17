
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.db import transaction
from django.db.models import Count, Avg, Q
from django.utils import timezone
from django.http import HttpResponse, JsonResponse
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.conf import settings

from datetime import timedelta, datetime, date
from django.db.models.functions import TruncDate, TruncWeek, TruncMonth

import csv
import os

from .models import *


# ==========================================
# COMMON HELPER FUNCTIONS
# ==========================================

def check_admin(request):

    if 'userid' not in request.session:
        return False

    if request.session.get('usertype') != 'Admin':
        return False

    return True


def check_user(request):

    if 'userid' not in request.session:
        return False

    if request.session.get('usertype') != 'User':
        return False

    return True


def get_logged_user(request):

    return get_object_or_404(
        Login,
        id=request.session['userid'],
        is_active=True
    )


def get_user_profile(request):

    return get_object_or_404(
        UserRegistration,
        login_id=request.session['userid']
    )


def get_queue_count(department):

    today = timezone.localdate()

    return Token.objects.filter(
        department=department,
        booking_date=today,
        status='waiting'
    ).count()


def update_queue_positions(department):

    today = timezone.localdate()

    tokens = Token.objects.filter(
        department=department,
        booking_date=today,
        status='waiting'
    ).order_by('booking_time', 'id')

    for position, token in enumerate(tokens, start=1):

        if token.queue_position != position:

            old_position = token.queue_position

            token.queue_position = position

            token.save(update_fields=['queue_position', 'updated_at'])

            QueueHistory.objects.create(
                token=token,
                action='reassigned',
                previous_position=old_position,
                current_position=position,
                counter=token.counter,
                remarks='Queue position updated.'
            )


def generate_token_number(department):

    today = timezone.localdate()

    prefix = ''.join(
        word[0].upper()
        for word in department.name.split()
        if word
    )[:4]

    count = Token.objects.filter(
        department=department,
        booking_date=today
    ).count()

    return f"{prefix}-{count + 1:03d}"


def get_patients_ahead(token):

    return Token.objects.filter(
        department=token.department,
        booking_date=token.booking_date,
        status='waiting',
        booking_time__lt=token.booking_time
    ).count() + Token.objects.filter(
        department=token.department,
        booking_date=token.booking_date,
        status='waiting',
        booking_time=token.booking_time,
        id__lt=token.id
    ).count()


def create_notification(user, token, notification_type, title, message):

    if not user.notification_enabled:
        return None

    notification = Notification.objects.create(
        user=user,
        token=token,
        notification_type=notification_type,
        title=title,
        message=message
    )

    if user.email:
        send_mail(
            subject=f"[MediQueue Hospital] {title}",
            message=message,
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@mediqueue.local'),
            recipient_list=[user.email],
            fail_silently=True,
        )

    return notification


# ==========================================
# WAITING TIME PREDICTION HELPER
# ==========================================

def predict_waiting_time(token):

    patients_ahead = get_patients_ahead(token)

    active_counters = Counter.objects.filter(
        department=token.department,
        status='active'
    ).count()

    if active_counters == 0:
        active_counters = 1

    average_duration = token.service.estimated_duration

    # Try loading the trained ML model.
    try:

        import joblib
        import numpy as np

        model_path = os.path.join(
            os.path.dirname(__file__),
            'ml_models',
            'waiting_time_model.pkl'
        )

        if os.path.exists(model_path):

            model = joblib.load(model_path)

            features = np.array([[
                token.queue_position,
                patients_ahead,
                active_counters,
                average_duration,
                token.department.id,
                timezone.localtime().hour,
                timezone.localtime().weekday()
            ]])

            predicted_time = float(model.predict(features)[0])

        else:

            predicted_time = (
                patients_ahead * average_duration
            ) / active_counters

    except Exception:

        predicted_time = (
            patients_ahead * average_duration
        ) / active_counters

    predicted_time = max(0, round(predicted_time, 2))

    token.predicted_waiting_time = predicted_time

    token.save(
        update_fields=['predicted_waiting_time', 'updated_at']
    )

    PredictionHistory.objects.create(
        token=token,
        department=token.department,
        queue_position=token.queue_position,
        patients_ahead=patients_ahead,
        active_counters=active_counters,
        average_service_duration=average_duration,
        predicted_waiting_time=predicted_time
    )

    return predicted_time


# ==========================================
# NOTIFICATION THRESHOLD HELPER
# ==========================================

def check_queue_notifications(department):

    today = timezone.localdate()

    waiting_tokens = Token.objects.filter(
        department=department,
        booking_date=today,
        status='waiting'
    ).select_related('user', 'service').order_by(
        'booking_time', 'id'
    )

    thresholds = {
        15: '15_ahead',
        10: '10_ahead',
        4: '4_ahead',
        2: '2_ahead'
    }

    for token in waiting_tokens:

        patients_ahead = get_patients_ahead(token)

        for threshold, notification_type in thresholds.items():

            if patients_ahead == threshold:

                already_sent = Notification.objects.filter(
                    token=token,
                    notification_type=notification_type
                ).exists()

                if not already_sent:

                    create_notification(
                        token.user,
                        token,
                        notification_type,
                        'Queue Reminder',
                        f'Your token {token.token_number} is approaching. '
                        f'{patients_ahead} patients are ahead of you.'
                    )


# ==========================================
# 1. HOME
# ==========================================

def home(request):

    return render(request, 'home.html')


# ==========================================
# 2. LOGIN
# ==========================================

def login(request):

    if request.method == 'POST':

        username = request.POST.get('username')
        password = request.POST.get('password')

        user = authenticate(
            request,
            username=username,
            password=password
        )

        if user is not None:

            if not user.is_active:

                messages.error(request, 'Your account is inactive.')
                return redirect('/login')

            auth_login(request, user)

            request.session['userid'] = user.id
            request.session['username'] = user.username

            if user.is_superuser or user.user_type == 'Admin':

                request.session['usertype'] = 'Admin'

                return redirect('/admin_home')

            elif user.user_type == 'User':

                request.session['usertype'] = 'User'

                return redirect('/user_home')

            else:

                auth_logout(request)
                request.session.flush()

                messages.error(request, 'Invalid user type.')

                return redirect('/login')

        else:

            messages.error(
                request,
                'Invalid username or password.'
            )

    return render(request, 'login.html')


# ==========================================
# 3. LOGOUT
# ==========================================

def logout(request):

    auth_logout(request)
    request.session.flush()

    return redirect('/')


# ==========================================
# 4. USER REGISTRATION
# ==========================================

def user_registration(request):

    if request.method == 'POST':

        name = request.POST.get('name')
        username = request.POST.get('username')
        email = request.POST.get('email')
        phone = request.POST.get('phone')
        address = request.POST.get('address')

        age = request.POST.get('age') or None
        gender = request.POST.get('gender')

        password = request.POST.get('password')
        confirm_password = request.POST.get('confirm_password')

        profile_image = request.FILES.get('profile_image')

        if not all([name, username, email, phone, password]):

            messages.error(
                request,
                'Please fill all required fields.'
            )

            return redirect('/user_registration')

        if password != confirm_password:

            messages.error(request, 'Passwords do not match.')

            return redirect('/user_registration')

        if Login.objects.filter(username=username).exists():

            messages.error(request, 'Username already exists.')

            return redirect('/user_registration')

        if Login.objects.filter(email=email).exists():

            messages.error(request, 'Email already exists.')

            return redirect('/user_registration')

        if UserRegistration.objects.filter(email=email).exists():

            messages.error(request, 'Email already exists.')

            return redirect('/user_registration')

        with transaction.atomic():

            user = Login.objects.create_user(
                username=username,
                email=email,
                password=password,
                user_type='User',
                view_pass=''
            )

            UserRegistration.objects.create(
                login=user,
                name=name,
                email=email,
                phone=phone,
                address=address,
                age=age,
                gender=gender,
                profile_image=profile_image
            )

        messages.success(
            request,
            'Registration completed successfully.'
        )

        return redirect('/login')

    return render(request, 'user_registration.html')


# ==========================================
# 5. ADMIN DASHBOARD
# ==========================================

def admin_home(request):

    if not check_admin(request):
        return redirect('/login')

    today = timezone.localdate()

    context = {

        'total_users': UserRegistration.objects.count(),

        'total_departments': Department.objects.count(),

        'total_services': Service.objects.count(),

        'total_counters': Counter.objects.count(),

        'active_counters': Counter.objects.filter(
            status='active'
        ).count(),

        'total_tokens': Token.objects.count(),

        'today_tokens': Token.objects.filter(
            booking_date=today
        ).count(),

        'waiting_tokens': Token.objects.filter(
            booking_date=today,
            status='waiting'
        ).count(),

        'serving_tokens': Token.objects.filter(
            booking_date=today,
            status='serving'
        ).count(),

        'completed_tokens': Token.objects.filter(
            booking_date=today,
            status='completed'
        ).count(),

        'cancelled_tokens': Token.objects.filter(
            booking_date=today,
            status='cancelled'
        ).count(),

        'total_reports': Report.objects.count(),

        'departments': Department.objects.annotate(
            waiting_count=Count(
                'tokens',
                filter=Q(
                    tokens__booking_date=today,
                    tokens__status='waiting'
                )
            )
        ).order_by('-waiting_count'),

    }

    return render(
        request,
        'ADMIN/home.html',
        context
    )


# ==========================================
# 6. USER DASHBOARD
# ==========================================

def user_home(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    today = timezone.localdate()

    context = {

        'user': user,

        'total_bookings': Token.objects.filter(
            user=user
        ).count(),

        'today_bookings': Token.objects.filter(
            user=user,
            booking_date=today
        ).count(),

        'active_tokens': Token.objects.filter(
            user=user,
            status__in=['waiting', 'serving']
        ).count(),

        'completed_tokens': Token.objects.filter(
            user=user,
            status='completed'
        ).count(),

        'recent_tokens': Token.objects.filter(
            user=user
        ).select_related(
            'department', 'service', 'counter'
        ).order_by('-created_at')[:5],

        'departments': Department.objects.filter(
            status='active'
        ),

        'unread_notifications': Notification.objects.filter(
            user=user,
            is_read=False
        ).count()

    }

    return render(
        request,
        'USER/home.html',
        context
    )


# ==========================================
# 7. USER PROFILE
# ==========================================

def user_profile(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    if request.method == 'POST':

        email = request.POST.get('email')

        if UserRegistration.objects.filter(
            email=email
        ).exclude(id=user.id).exists():

            messages.error(request, 'Email already exists.')

            return redirect('/user_profile')

        user.name = request.POST.get('name')
        user.email = email
        user.phone = request.POST.get('phone')
        user.address = request.POST.get('address')

        user.age = request.POST.get('age') or None
        user.gender = request.POST.get('gender')

        if request.FILES.get('profile_image'):

            user.profile_image = request.FILES.get('profile_image')

        user.save()

        user.login.email = email
        user.login.save(update_fields=['email'])

        messages.success(request, 'Profile updated successfully.')

        return redirect('/user_profile')

    return render(
        request,
        'USER/profile.html',
        {'user': user}
    )


# ==========================================
# 8. VIEW DEPARTMENTS - ADMIN
# ==========================================

def view_departments(request):

    if not check_admin(request):
        return redirect('/login')

    departments = Department.objects.annotate(
        total_tokens=Count('tokens')
    ).order_by('name')

    return render(
        request,
        'ADMIN/view_departments.html',
        {'departments': departments}
    )


# ==========================================
# 9. ADD DEPARTMENT - ADMIN
# ==========================================

def add_department(request):

    if not check_admin(request):
        return redirect('/login')

    if request.method == 'POST':

        name = request.POST.get('name')
        description = request.POST.get('description')
        location = request.POST.get('location')

        if not name:

            messages.error(request, 'Department name is required.')

            return redirect('/add_department')

        if Department.objects.filter(name__iexact=name).exists():

            messages.error(request, 'Department already exists.')

            return redirect('/add_department')

        Department.objects.create(
            name=name,
            description=description,
            location=location
        )

        messages.success(request, 'Department added successfully.')

        return redirect('/view_departments')

    return render(
        request,
        'ADMIN/add_department.html'
    )


# ==========================================
# 10. UPDATE DEPARTMENT - ADMIN
# ==========================================

def update_department(request, department_id):

    if not check_admin(request):
        return redirect('/login')

    department = get_object_or_404(
        Department,
        id=department_id
    )

    if request.method == 'POST':

        name = request.POST.get('name')

        if Department.objects.filter(
            name__iexact=name
        ).exclude(id=department.id).exists():

            messages.error(request, 'Department already exists.')

            return redirect(f'/update_department/{department.id}')

        department.name = name
        department.description = request.POST.get('description')
        department.location = request.POST.get('location')
        department.status = request.POST.get('status')

        department.save()

        messages.success(request, 'Department updated successfully.')

        return redirect('/view_departments')

    return render(
        request,
        'ADMIN/update_department.html',
        {'department': department}
    )


# ==========================================
# 11. DELETE DEPARTMENT - ADMIN
# ==========================================

def delete_department(request, department_id):

    if not check_admin(request):
        return redirect('/login')

    department = get_object_or_404(
        Department,
        id=department_id
    )

    if request.method == 'POST':

        if Token.objects.filter(department=department).exists():

            messages.error(
                request,
                'Cannot delete department with existing token history. '
                'Deactivate it instead.'
            )

            return redirect('/view_departments')

        department.delete()

        messages.success(request, 'Department deleted successfully.')

    return redirect('/view_departments')


# ==========================================
# 12. VIEW DEPARTMENTS - USER
# ==========================================

def user_view_departments(request):

    if not check_user(request):
        return redirect('/login')

    departments = Department.objects.filter(
        status='active'
    ).prefetch_related('services')

    return render(
        request,
        'USER/view_departments.html',
        {'departments': departments}
    )


# ==========================================
# 13. VIEW SERVICES - ADMIN
# ==========================================

def view_services(request):

    if not check_admin(request):
        return redirect('/login')

    services = Service.objects.select_related(
        'department'
    ).order_by('department__name', 'name')

    return render(
        request,
        'ADMIN/view_services.html',
        {'services': services}
    )


# ==========================================
# 14. ADD SERVICE - ADMIN
# ==========================================

def add_service(request):

    if not check_admin(request):
        return redirect('/login')

    departments = Department.objects.filter(status='active')

    if request.method == 'POST':

        department_id = request.POST.get('department')
        name = request.POST.get('name')
        description = request.POST.get('description')
        duration = request.POST.get('estimated_duration')

        department = get_object_or_404(
            Department,
            id=department_id,
            status='active'
        )

        try:

            duration = int(duration)

            if duration <= 0:
                raise ValueError

        except (ValueError, TypeError):

            messages.error(request, 'Invalid service duration.')

            return redirect('/add_service')

        if Service.objects.filter(
            department=department,
            name__iexact=name
        ).exists():

            messages.error(request, 'Service already exists.')

            return redirect('/add_service')

        Service.objects.create(
            department=department,
            name=name,
            description=description,
            estimated_duration=duration
        )

        messages.success(request, 'Service added successfully.')

        return redirect('/view_services')

    return render(
        request,
        'ADMIN/add_service.html',
        {'departments': departments}
    )


# ==========================================
# 15. UPDATE SERVICE - ADMIN
# ==========================================

def update_service(request, service_id):

    if not check_admin(request):
        return redirect('/login')

    service = get_object_or_404(Service, id=service_id)

    departments = Department.objects.filter(status='active')

    if request.method == 'POST':

        try:

            duration = int(
                request.POST.get('estimated_duration')
            )

            if duration <= 0:
                raise ValueError

        except (ValueError, TypeError):

            messages.error(request, 'Invalid service duration.')

            return redirect(f'/update_service/{service.id}')

        service.department = get_object_or_404(
            Department,
            id=request.POST.get('department')
        )

        service.name = request.POST.get('name')
        service.description = request.POST.get('description')
        service.estimated_duration = duration
        service.status = request.POST.get('status')

        service.save()

        messages.success(request, 'Service updated successfully.')

        return redirect('/view_services')

    return render(
        request,
        'ADMIN/update_service.html',
        {
            'service': service,
            'departments': departments
        }
    )


# ==========================================
# 16. DELETE SERVICE - ADMIN
# ==========================================

def delete_service(request, service_id):

    if not check_admin(request):
        return redirect('/login')

    service = get_object_or_404(Service, id=service_id)

    if request.method == 'POST':

        if Token.objects.filter(service=service).exists():

            messages.error(
                request,
                'Cannot delete a service with existing token history. '
                'Deactivate it instead.'
            )

        else:

            service.delete()

            messages.success(request, 'Service deleted successfully.')

    return redirect('/view_services')


# ==========================================
# 17. VIEW COUNTERS - ADMIN
# ==========================================

def view_counters(request):

    if not check_admin(request):
        return redirect('/login')

    counters = Counter.objects.select_related(
        'department'
    ).annotate(
        active_tokens=Count(
            'tokens',
            filter=Q(tokens__status__in=['waiting', 'serving'])
        )
    ).order_by('department__name', 'counter_number')

    return render(
        request,
        'ADMIN/view_counters.html',
        {'counters': counters}
    )


# ==========================================
# 18. ADD COUNTER - ADMIN
# ==========================================

def add_counter(request):

    if not check_admin(request):
        return redirect('/login')

    departments = Department.objects.filter(status='active')

    if request.method == 'POST':

        department = get_object_or_404(
            Department,
            id=request.POST.get('department'),
            status='active'
        )

        counter_number = request.POST.get('counter_number')
        counter_name = request.POST.get('counter_name')

        if Counter.objects.filter(
            department=department,
            counter_number=counter_number
        ).exists():

            messages.error(request, 'Counter number already exists.')

            return redirect('/add_counter')

        Counter.objects.create(
            department=department,
            counter_number=counter_number,
            counter_name=counter_name
        )

        messages.success(request, 'Counter added successfully.')

        return redirect('/view_counters')

    return render(
        request,
        'ADMIN/add_counter.html',
        {'departments': departments}
    )


# ==========================================
# 19. UPDATE COUNTER - ADMIN
# ==========================================

def update_counter(request, counter_id):

    if not check_admin(request):
        return redirect('/login')

    counter = get_object_or_404(Counter, id=counter_id)

    departments = Department.objects.filter(status='active')

    if request.method == 'POST':

        department = get_object_or_404(
            Department,
            id=request.POST.get('department')
        )

        counter_number = request.POST.get('counter_number')

        if Counter.objects.filter(
            department=department,
            counter_number=counter_number
        ).exclude(id=counter.id).exists():

            messages.error(request, 'Counter number already exists.')

            return redirect(f'/update_counter/{counter.id}')

        counter.department = department
        counter.counter_number = counter_number
        counter.counter_name = request.POST.get('counter_name')

        new_status = request.POST.get('status')

        if new_status != 'active':

            if counter.tokens.filter(status='serving').exists():

                messages.error(
                    request,
                    'Cannot deactivate a counter while it is serving a patient.'
                )

                return redirect(f'/update_counter/{counter.id}')

        counter.status = new_status

        counter.save()

        messages.success(request, 'Counter updated successfully.')

        return redirect('/view_counters')

    return render(
        request,
        'ADMIN/update_counter.html',
        {
            'counter': counter,
            'departments': departments
        }
    )


# ==========================================
# 20. DELETE COUNTER - ADMIN
# ==========================================

def delete_counter(request, counter_id):

    if not check_admin(request):
        return redirect('/login')

    counter = get_object_or_404(Counter, id=counter_id)

    if request.method == 'POST':

        if counter.tokens.filter(
            status__in=['waiting', 'serving']
        ).exists():

            messages.error(
                request,
                'Cannot delete a counter with active tokens.'
            )

        else:

            counter.delete()

            messages.success(request, 'Counter deleted successfully.')

    return redirect('/view_counters')



# ==========================================
# 21. GENERATE DIGITAL TOKEN - USER
# ==========================================

def generate_token(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    departments = Department.objects.filter(status='active')

    if request.method == 'POST':

        department_id = request.POST.get('department')
        service_id = request.POST.get('service')

        department = get_object_or_404(
            Department,
            id=department_id,
            status='active'
        )

        service = get_object_or_404(
            Service,
            id=service_id,
            department=department,
            status='active'
        )

        today = timezone.localdate()

        if Token.objects.filter(
            user=user,
            booking_date=today,
            status__in=['waiting', 'serving']
        ).exists():

            messages.error(
                request,
                'You already have an active token.'
            )

            return redirect('/user_view_tokens')

        with transaction.atomic():

            # Lock department while generating token.
            Department.objects.select_for_update().get(
                id=department.id
            )

            token_number = generate_token_number(department)

            waiting_count = Token.objects.filter(
                department=department,
                booking_date=today,
                status='waiting'
            ).count()

            active_counters = Counter.objects.filter(
                department=department,
                status='active'
            ).annotate(
                workload=Count(
                    'tokens',
                    filter=Q(
                        tokens__status__in=['waiting', 'serving']
                    )
                )
            ).order_by('workload', 'counter_number')

            assigned_counter = active_counters.first()

            token = Token.objects.create(
                user=user,
                department=department,
                service=service,
                counter=assigned_counter,
                token_number=token_number,
                queue_position=waiting_count + 1,
                status='waiting'
            )

            QueueHistory.objects.create(
                token=token,
                action='generated',
                previous_position=0,
                current_position=token.queue_position,
                counter=assigned_counter,
                remarks='Digital token generated.'
            )

            predicted_time = predict_waiting_time(token)

            create_notification(
                user,
                token,
                'general',
                'Token Generated Successfully',
                f'Your token number is {token.token_number}. '
                f'Estimated waiting time is {predicted_time} minutes.'
            )

        messages.success(
            request,
            f'Token {token.token_number} generated successfully.'
        )

        return redirect(f'/token_details/{token.id}')

    return render(
        request,
        'USER/generate_token.html',
        {'departments': departments}
    )


# ==========================================
# 22. GET SERVICES BY DEPARTMENT - USER
# ==========================================

def get_department_services(request):

    if not check_user(request):
        return redirect('/login')

    department_id = request.GET.get('department_id')

    services = Service.objects.filter(
        department_id=department_id,
        department__status='active',
        status='active'
    ).values(
        'id',
        'name',
        'estimated_duration'
    )

    return JsonResponse(
        list(services),
        safe=False
    )


# ==========================================
# 23. TOKEN DETAILS - USER
# ==========================================

def token_details(request, token_id):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    token = get_object_or_404(
        Token.objects.select_related(
            'department',
            'service',
            'counter',
            'user'
        ),
        id=token_id,
        user=user
    )

    patients_ahead = get_patients_ahead(token)

    context = {

        'token': token,

        'patients_ahead': patients_ahead,

        'predicted_waiting_time': token.predicted_waiting_time,

        'current_serving': Token.objects.filter(
            department=token.department,
            booking_date=token.booking_date,
            status='serving'
        ).first()

    }

    return render(
        request,
        'USER/token_details.html',
        context
    )


# ==========================================
# 24. VIEW MY TOKENS - USER
# ==========================================

def user_view_tokens(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    tokens = Token.objects.filter(
        user=user
    ).select_related(
        'department',
        'service',
        'counter'
    ).order_by('-created_at')

    return render(
        request,
        'USER/view_tokens.html',
        {'tokens': tokens}
    )


# ==========================================
# 25. CANCEL TOKEN - USER
# ==========================================

def cancel_token(request, token_id):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    token = get_object_or_404(
        Token,
        id=token_id,
        user=user
    )

    if request.method == 'POST':

        if token.status != 'waiting':

            messages.error(
                request,
                'Only waiting tokens can be cancelled.'
            )

            return redirect('/user_view_tokens')

        with transaction.atomic():

            token = Token.objects.select_for_update().get(
                id=token.id
            )

            old_position = token.queue_position

            token.status = 'cancelled'
            token.cancellation_reason = request.POST.get(
                'reason',
                'Cancelled by patient'
            )

            token.save(
                update_fields=[
                    'status',
                    'cancellation_reason',
                    'updated_at'
                ]
            )

            QueueHistory.objects.create(
                token=token,
                action='cancelled',
                previous_position=old_position,
                current_position=0,
                counter=token.counter,
                remarks=token.cancellation_reason
            )

            update_queue_positions(token.department)

            check_queue_notifications(token.department)

        messages.success(request, 'Token cancelled successfully.')

    return redirect('/user_view_tokens')


# ==========================================
# 26. VIEW ALL TOKENS - ADMIN
# ==========================================

def view_tokens_admin(request):

    if not check_admin(request):
        return redirect('/login')

    tokens = Token.objects.select_related(
        'user',
        'department',
        'service',
        'counter'
    ).order_by('-created_at')

    status = request.GET.get('status')
    department_id = request.GET.get('department')

    if status:

        tokens = tokens.filter(status=status)

    if department_id:

        tokens = tokens.filter(department_id=department_id)

    departments = Department.objects.all()

    context = {

        'tokens': tokens,

        'departments': departments,

        'selected_status': status,

        'selected_department': department_id

    }

    return render(
        request,
        'ADMIN/view_tokens.html',
        context
    )


# ==========================================
# 27. VIEW DEPARTMENT QUEUE - ADMIN
# ==========================================

def department_queue(request, department_id):

    if not check_admin(request):
        return redirect('/login')

    department = get_object_or_404(
        Department,
        id=department_id
    )

    today = timezone.localdate()

    waiting_tokens = Token.objects.filter(
        department=department,
        booking_date=today,
        status='waiting'
    ).select_related(
        'user',
        'service',
        'counter'
    ).order_by('booking_time', 'id')

    serving_tokens = Token.objects.filter(
        department=department,
        booking_date=today,
        status='serving'
    ).select_related(
        'user',
        'counter',
        'service'
    )

    context = {

        'department': department,

        'waiting_tokens': waiting_tokens,

        'serving_tokens': serving_tokens,

        'waiting_count': waiting_tokens.count(),

        'completed_count': Token.objects.filter(
            department=department,
            booking_date=today,
            status='completed'
        ).count(),

        'counters': Counter.objects.filter(
            department=department
        )

    }

    return render(
        request,
        'ADMIN/department_queue.html',
        context
    )


# ==========================================
# 28. CALL NEXT TOKEN - ADMIN
# ==========================================

def call_next_token(request, counter_id):

    if not check_admin(request):
        return redirect('/login')

    counter = get_object_or_404(
        Counter,
        id=counter_id,
        status='active'
    )

    if request.method == 'POST':

        today = timezone.localdate()

        with transaction.atomic():

            locked_counter = Counter.objects.select_for_update().get(
                id=counter.id
            )

            current_token = Token.objects.select_for_update().filter(
                counter=locked_counter,
                booking_date=today,
                status='serving'
            ).first()

            if current_token:

                messages.error(
                    request,
                    'Complete the current token before calling another.'
                )

                return redirect(
                    f'/department_queue/{counter.department.id}'
                )

            next_token = Token.objects.select_for_update().filter(
                department=counter.department,
                booking_date=today,
                status='waiting'
            ).order_by(
                'booking_time',
                'id'
            ).first()

            if not next_token:

                messages.info(
                    request,
                    'No waiting tokens available.'
                )

                return redirect(
                    f'/department_queue/{counter.department.id}'
                )

            old_position = next_token.queue_position

            next_token.counter = locked_counter
            next_token.status = 'serving'
            next_token.called_time = timezone.now()
            next_token.queue_position = 0

            next_token.save(
                update_fields=[
                    'counter',
                    'status',
                    'called_time',
                    'queue_position',
                    'updated_at'
                ]
            )

            QueueHistory.objects.create(
                token=next_token,
                action='called',
                previous_position=old_position,
                current_position=0,
                counter=locked_counter,
                remarks='Token called by administrator.'
            )

            if next_token.booking_time:

                booking_datetime = timezone.make_aware(
                    datetime.combine(
                        next_token.booking_date,
                        next_token.booking_time
                    )
                )

                actual_waiting = (
                    timezone.now() - booking_datetime
                ).total_seconds() / 60

                next_token.actual_waiting_time = round(
                    max(0, actual_waiting),
                    2
                )

                next_token.save(
                    update_fields=[
                        'actual_waiting_time',
                        'updated_at'
                    ]
                )

            create_notification(
                next_token.user,
                next_token,
                'token_called',
                'Your Token Has Been Called',
                f'Your token {next_token.token_number} has been called. '
                f'Please visit {locked_counter.counter_name}.'
            )

            update_queue_positions(counter.department)

            check_queue_notifications(counter.department)

        messages.success(
            request,
            f'Token {next_token.token_number} called successfully.'
        )

    return redirect(
        f'/department_queue/{counter.department.id}'
    )


# ==========================================
# 29. COMPLETE TOKEN - ADMIN
# ==========================================

def complete_token(request, token_id):

    if not check_admin(request):
        return redirect('/login')

    token = get_object_or_404(
        Token.objects.select_related('department', 'counter'),
        id=token_id
    )

    if request.method == 'POST':

        if token.status != 'serving':

            messages.error(
                request,
                'Only serving tokens can be completed.'
            )

            return redirect('/view_tokens_admin')

        with transaction.atomic():

            token = Token.objects.select_for_update().get(
                id=token.id
            )

            token.status = 'completed'
            token.completed_time = timezone.now()

            token.save(
                update_fields=[
                    'status',
                    'completed_time',
                    'updated_at'
                ]
            )

            QueueHistory.objects.create(
                token=token,
                action='completed',
                previous_position=0,
                current_position=0,
                counter=token.counter,
                remarks='Consultation completed.'
            )

            create_notification(
                token.user,
                token,
                'general',
                'Consultation Completed',
                f'Your token {token.token_number} has been completed.'
            )

            update_queue_positions(token.department)

            check_queue_notifications(token.department)

        messages.success(
            request,
            'Token marked as completed.'
        )

    return redirect('/view_tokens_admin')


# ==========================================
# 30. SKIP TOKEN - ADMIN
# ==========================================

def skip_token(request, token_id):

    if not check_admin(request):
        return redirect('/login')

    token = get_object_or_404(
        Token.objects.select_related('department', 'counter'),
        id=token_id
    )

    if request.method == 'POST':

        if token.status != 'serving':

            messages.error(
                request,
                'Only serving tokens can be skipped.'
            )

            return redirect('/view_tokens_admin')

        with transaction.atomic():

            old_position = token.queue_position

            token.status = 'skipped'

            token.save(
                update_fields=['status', 'updated_at']
            )

            QueueHistory.objects.create(
                token=token,
                action='skipped',
                previous_position=old_position,
                current_position=0,
                counter=token.counter,
                remarks='Token skipped by administrator.'
            )

            create_notification(
                token.user,
                token,
                'general',
                'Token Skipped',
                f'Your token {token.token_number} was skipped. '
                f'Please contact the hospital counter.'
            )

            update_queue_positions(token.department)

            check_queue_notifications(token.department)

        messages.warning(request, 'Token skipped successfully.')

    return redirect('/view_tokens_admin')


# ==========================================
# 31. REASSIGN TOKEN COUNTER - ADMIN
# ==========================================

def reassign_token_counter(request, token_id):

    if not check_admin(request):
        return redirect('/login')

    token = get_object_or_404(
        Token.objects.select_related('department'),
        id=token_id
    )

    if request.method == 'POST':

        if token.status not in ['waiting', 'serving']:

            messages.error(request, 'Token cannot be reassigned.')

            return redirect('/view_tokens_admin')

        counter = get_object_or_404(
            Counter,
            id=request.POST.get('counter'),
            department=token.department,
            status='active'
        )

        if counter.tokens.filter(status='serving').exists():

            messages.error(
                request,
                'This counter is currently serving another patient.'
            )

            return redirect('/view_tokens_admin')

        old_counter = token.counter

        token.counter = counter
        token.save(update_fields=['counter', 'updated_at'])

        QueueHistory.objects.create(
            token=token,
            action='reassigned',
            previous_position=token.queue_position,
            current_position=token.queue_position,
            counter=counter,
            remarks='Counter reassigned.'
        )

        create_notification(
            token.user,
            token,
            'counter_change',
            'Counter Changed',
            f'Your token has been assigned to {counter.counter_name}.'
        )

        messages.success(request, 'Counter reassigned successfully.')

    return redirect('/view_tokens_admin')


# ==========================================
# 32. BOOKING HISTORY - USER
# ==========================================

def user_booking_history(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    tokens = Token.objects.filter(
        user=user
    ).select_related(
        'department',
        'service',
        'counter'
    ).order_by('-booking_date', '-booking_time')

    return render(
        request,
        'USER/booking_history.html',
        {'tokens': tokens}
    )


# ==========================================
# 33. VIEW QUEUE STATUS - USER
# ==========================================

def user_queue_status(request, token_id):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    token = get_object_or_404(
        Token.objects.select_related(
            'department',
            'service',
            'counter'
        ),
        id=token_id,
        user=user
    )

    patients_ahead = get_patients_ahead(token)

    current_serving = Token.objects.filter(
        department=token.department,
        booking_date=token.booking_date,
        status='serving'
    ).first()

    context = {

        'token': token,

        'patients_ahead': patients_ahead,

        'current_serving': current_serving,

        'waiting_count': Token.objects.filter(
            department=token.department,
            booking_date=token.booking_date,
            status='waiting'
        ).count(),

        'predicted_waiting_time': token.predicted_waiting_time

    }

    return render(
        request,
        'USER/queue_status.html',
        context
    )


# ==========================================
# 34. VIEW NOTIFICATIONS - USER
# ==========================================

def user_notifications(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    notifications = Notification.objects.filter(
        user=user
    ).select_related(
        'token'
    ).order_by('-sent_at')

    return render(
        request,
        'USER/notifications.html',
        {'notifications': notifications}
    )


# ==========================================
# 35. MARK NOTIFICATION AS READ - USER
# ==========================================

def mark_notification_read(request, notification_id):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    notification = get_object_or_404(
        Notification,
        id=notification_id,
        user=user
    )

    if request.method == 'POST':

        notification.is_read = True

        notification.save(update_fields=['is_read'])

        messages.success(
            request,
            'Notification marked as read.'
        )

    return redirect('/user_notifications')


# ==========================================
# 36. MARK ALL NOTIFICATIONS AS READ - USER
# ==========================================

def mark_all_notifications_read(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    if request.method == 'POST':

        Notification.objects.filter(
            user=user,
            is_read=False
        ).update(is_read=True)

        messages.success(
            request,
            'All notifications marked as read.'
        )

    return redirect('/user_notifications')


# ==========================================
# 37. NOTIFICATION SETTINGS - USER
# ==========================================

def notification_settings(request):

    if not check_user(request):
        return redirect('/login')

    user = get_user_profile(request)

    if request.method == 'POST':

        user.notification_enabled = (
            request.POST.get('notification_enabled') == 'on'
        )

        user.save(update_fields=['notification_enabled'])

        messages.success(
            request,
            'Notification settings updated successfully.'
        )

        return redirect('/notification_settings')

    return render(
        request,
        'USER/notification_settings.html',
        {'user': user}
    )


# ==========================================
# 38. VIEW ALL PATIENTS - ADMIN
# ==========================================

def view_patients(request):

    if not check_admin(request):
        return redirect('/login')

    patients = UserRegistration.objects.select_related(
        'login'
    ).annotate(
        total_visits=Count('tokens')
    ).order_by('-created_at')

    search = request.GET.get('search')

    if search:

        patients = patients.filter(
            Q(name__icontains=search) |
            Q(email__icontains=search) |
            Q(phone__icontains=search)
        )

    return render(
        request,
        'ADMIN/view_patients.html',
        {
            'patients': patients,
            'search': search
        }
    )


# ==========================================
# 39. VIEW PATIENT DETAILS - ADMIN
# ==========================================

def patient_details(request, patient_id):

    if not check_admin(request):
        return redirect('/login')

    patient = get_object_or_404(
        UserRegistration,
        id=patient_id
    )

    tokens = Token.objects.filter(
        user=patient
    ).select_related(
        'department',
        'service',
        'counter'
    ).order_by('-created_at')

    context = {

        'patient': patient,

        'tokens': tokens,

        'total_visits': tokens.count(),

        'completed_visits': tokens.filter(
            status='completed'
        ).count(),

        'cancelled_visits': tokens.filter(
            status='cancelled'
        ).count(),

        'departments_visited': Department.objects.filter(
            tokens__user=patient
        ).annotate(
            visit_count=Count('tokens')
        ).order_by('-visit_count')

    }

    return render(
        request,
        'ADMIN/patient_details.html',
        context
    )


# ==========================================
# 40. VIEW QUEUE HISTORY - ADMIN
# ==========================================

def view_queue_history(request):

    if not check_admin(request):
        return redirect('/login')

    histories = QueueHistory.objects.select_related(
        'token',
        'token__user',
        'token__department',
        'counter'
    ).order_by('-created_at')

    department_id = request.GET.get('department')
    action = request.GET.get('action')

    if department_id:

        histories = histories.filter(
            token__department_id=department_id
        )

    if action:

        histories = histories.filter(action=action)

    departments = Department.objects.all()

    return render(
        request,
        'ADMIN/view_queue_history.html',
        {
            'histories': histories,
            'departments': departments
        }
    )


# ==========================================
# 41. ADMIN ANALYTICS DASHBOARD
# ==========================================

def admin_analytics(request):

    if not check_admin(request):
        return redirect('/login')

    today = timezone.localdate()

    departments = Department.objects.annotate(

        total_tokens=Count('tokens'),

        today_tokens=Count(
            'tokens',
            filter=Q(tokens__booking_date=today)
        ),

        waiting_tokens=Count(
            'tokens',
            filter=Q(
                tokens__booking_date=today,
                tokens__status='waiting'
            )
        ),

        completed_tokens=Count(
            'tokens',
            filter=Q(
                tokens__booking_date=today,
                tokens__status='completed'
            )
        )

    ).order_by('-today_tokens')

    most_visited_patients = UserRegistration.objects.annotate(
        visit_count=Count(
            'tokens',
            filter=Q(tokens__status='completed')
        )
    ).order_by('-visit_count')[:10]

    average_waiting = Token.objects.filter(
        booking_date=today,
        actual_waiting_time__isnull=False
    ).aggregate(
        average=Avg('actual_waiting_time')
    )['average'] or 0

    context = {

        'departments': departments,

        'most_visited_patients': most_visited_patients,

        'total_patients': UserRegistration.objects.count(),

        'today_tokens': Token.objects.filter(
            booking_date=today
        ).count(),

        'total_completed': Token.objects.filter(
            booking_date=today,
            status='completed'
        ).count(),

        'total_cancelled': Token.objects.filter(
            booking_date=today,
            status='cancelled'
        ).count(),

        'average_waiting': round(average_waiting, 2),

        'highest_volume_department': departments.first()

    }

    return render(
        request,
        'ADMIN/analytics.html',
        context
    )


# ==========================================
# 42. DEPARTMENT-WISE ANALYTICS
# ==========================================

def department_analytics(request, department_id):

    if not check_admin(request):
        return redirect('/login')

    department = get_object_or_404(
        Department,
        id=department_id
    )

    today = timezone.localdate()

    tokens = Token.objects.filter(
        department=department
    )

    context = {

        'department': department,

        'total_tokens': tokens.count(),

        'today_tokens': tokens.filter(
            booking_date=today
        ).count(),

        'completed_tokens': tokens.filter(
            booking_date=today,
            status='completed'
        ).count(),

        'waiting_tokens': tokens.filter(
            booking_date=today,
            status='waiting'
        ).count(),

        'cancelled_tokens': tokens.filter(
            booking_date=today,
            status='cancelled'
        ).count(),

        'average_waiting': tokens.filter(
            actual_waiting_time__isnull=False
        ).aggregate(
            average=Avg('actual_waiting_time')
        )['average'] or 0,

        'counters': Counter.objects.filter(
            department=department
        ).annotate(
            total_handled=Count(
                'tokens',
                filter=Q(tokens__status='completed')
            )
        )

    }

    return render(
        request,
        'ADMIN/department_analytics.html',
        context
    )


# ==========================================
# 43. DAILY ANALYTICS
# ==========================================

def daily_analytics(request):

    if not check_admin(request):
        return redirect('/login')

    selected_date = request.GET.get('date')

    try:

        report_date = (
            date.fromisoformat(selected_date)
            if selected_date
            else timezone.localdate()
        )

    except ValueError:

        messages.error(request, 'Invalid date.')

        return redirect('/daily_analytics')

    tokens = Token.objects.filter(
        booking_date=report_date
    )

    departments = Department.objects.annotate(
        total_tokens=Count(
            'tokens',
            filter=Q(tokens__booking_date=report_date)
        ),
        completed=Count(
            'tokens',
            filter=Q(
                tokens__booking_date=report_date,
                tokens__status='completed'
            )
        ),
        cancelled=Count(
            'tokens',
            filter=Q(
                tokens__booking_date=report_date,
                tokens__status='cancelled'
            )
        )
    )

    context = {

        'report_date': report_date,

        'total_tokens': tokens.count(),

        'waiting': tokens.filter(status='waiting').count(),

        'serving': tokens.filter(status='serving').count(),

        'completed': tokens.filter(status='completed').count(),

        'cancelled': tokens.filter(status='cancelled').count(),

        'departments': departments

    }

    return render(
        request,
        'ADMIN/daily_analytics.html',
        context
    )


# ==========================================
# 44. WEEKLY ANALYTICS
# ==========================================

def weekly_analytics(request):

    if not check_admin(request):
        return redirect('/login')

    today = timezone.localdate()

    start_date = today - timedelta(days=6)

    tokens = Token.objects.filter(
        booking_date__range=[start_date, today]
    )

    daily_data = tokens.values(
        'booking_date'
    ).annotate(
        total=Count('id')
    ).order_by('booking_date')

    departments = Department.objects.annotate(
        total_tokens=Count(
            'tokens',
            filter=Q(
                tokens__booking_date__range=[start_date, today]
            )
        )
    ).order_by('-total_tokens')

    context = {

        'start_date': start_date,

        'end_date': today,

        'total_tokens': tokens.count(),

        'completed': tokens.filter(status='completed').count(),

        'cancelled': tokens.filter(status='cancelled').count(),

        'daily_data': daily_data,

        'departments': departments

    }

    return render(
        request,
        'ADMIN/weekly_analytics.html',
        context
    )


# ==========================================
# 45. MONTHLY ANALYTICS
# ==========================================

def monthly_analytics(request):

    if not check_admin(request):
        return redirect('/login')

    today = timezone.localdate()

    start_date = today.replace(day=1)

    tokens = Token.objects.filter(
        booking_date__range=[start_date, today]
    )

    weekly_data = tokens.annotate(
        week=TruncWeek('booking_date')
    ).values(
        'week'
    ).annotate(
        total=Count('id')
    ).order_by('week')

    departments = Department.objects.annotate(
        total_tokens=Count(
            'tokens',
            filter=Q(
                tokens__booking_date__range=[start_date, today]
            )
        )
    ).order_by('-total_tokens')

    context = {

        'start_date': start_date,

        'end_date': today,

        'total_tokens': tokens.count(),

        'completed': tokens.filter(status='completed').count(),

        'cancelled': tokens.filter(status='cancelled').count(),

        'weekly_data': weekly_data,

        'departments': departments

    }

    return render(
        request,
        'ADMIN/monthly_analytics.html',
        context
    )


# ==========================================
# 46. CROWD MONITORING - ADMIN
# ==========================================

def crowd_monitoring(request):

    if not check_admin(request):
        return redirect('/login')

    today = timezone.localdate()

    departments = Department.objects.annotate(
        waiting_count=Count(
            'tokens',
            filter=Q(
                tokens__booking_date=today,
                tokens__status='waiting'
            )
        ),
        serving_count=Count(
            'tokens',
            filter=Q(
                tokens__booking_date=today,
                tokens__status='serving'
            )
        ),
        active_counter_count=Count(
            'counters',
            filter=Q(counters__status='active')
        )
    )

    for department in departments:

        count = department.waiting_count

        # Illustrative configurable crowd thresholds.
        if count >= 50:
            level = 'high'

        elif count >= 20:
            level = 'medium'

        else:
            level = 'low'

        CrowdHistory.objects.create(
            department=department,
            total_waiting=count,
            active_counters=department.active_counter_count,
            crowd_level=level
        )

    return render(
        request,
        'ADMIN/crowd_monitoring.html',
        {'departments': departments}
    )


# ==========================================
# 47. CROWD HISTORY - ADMIN
# ==========================================

def crowd_history(request):

    if not check_admin(request):
        return redirect('/login')

    histories = CrowdHistory.objects.select_related(
        'department'
    ).order_by('-recorded_at')

    department_id = request.GET.get('department')

    if department_id:

        histories = histories.filter(
            department_id=department_id
        )

    return render(
        request,
        'ADMIN/crowd_history.html',
        {
            'histories': histories,
            'departments': Department.objects.all()
        }
    )


# ==========================================
# 48. PREDICTION HISTORY - ADMIN
# ==========================================

def prediction_history(request):

    if not check_admin(request):
        return redirect('/login')

    predictions = PredictionHistory.objects.select_related(
        'token',
        'department',
        'token__user'
    ).order_by('-prediction_date')

    return render(
        request,
        'ADMIN/prediction_history.html',
        {'predictions': predictions}
    )

# ==========================================
# 49. GENERATE REPORT - ADMIN
# ==========================================

def generate_report(request):

    if not check_admin(request):
        return redirect('/login')

    departments = Department.objects.all()

    if request.method == 'POST':

        report_type = request.POST.get('report_type')

        start_date = request.POST.get('start_date')
        end_date = request.POST.get('end_date')

        department_id = request.POST.get('department') or None

        try:

            start_date = date.fromisoformat(start_date)
            end_date = date.fromisoformat(end_date)

            if end_date < start_date:
                raise ValueError

        except (ValueError, TypeError):

            messages.error(request, 'Please select a valid date range.')

            return redirect('/generate_report')

        valid_types = [
            'daily',
            'weekly',
            'monthly',
            'department',
            'counter',
            'patient',
            'queue',
            'prediction',
            'crowd'
        ]

        if report_type not in valid_types:

            messages.error(request, 'Invalid report type.')

            return redirect('/generate_report')

        department = None

        if department_id:

            department = get_object_or_404(
                Department,
                id=department_id
            )

        tokens = Token.objects.filter(
            booking_date__range=[start_date, end_date]
        )

        if department:

            tokens = tokens.filter(department=department)

        total_tokens = tokens.count()

        completed_tokens = tokens.filter(
            status='completed'
        ).count()

        cancelled_tokens = tokens.filter(
            status='cancelled'
        ).count()

        average_waiting = tokens.filter(
            actual_waiting_time__isnull=False
        ).aggregate(
            average=Avg('actual_waiting_time')
        )['average'] or 0

        report = Report.objects.create(

            department=department,

            report_type=report_type,

            title=f'{report_type.title()} Hospital Report',

            start_date=start_date,

            end_date=end_date,

            total_tokens=total_tokens,

            completed_tokens=completed_tokens,

            cancelled_tokens=cancelled_tokens,

            average_waiting_time=round(
                average_waiting,
                2
            )

        )

        messages.success(
            request,
            'Report generated successfully.'
        )

        return redirect(f'/view_report/{report.id}')

    return render(
        request,
        'ADMIN/generate_report.html',
        {'departments': departments}
    )


# ==========================================
# 50. VIEW GENERATED REPORT - ADMIN
# ==========================================

def view_report(request, report_id):

    if not check_admin(request):
        return redirect('/login')

    report = get_object_or_404(
        Report,
        id=report_id
    )

    tokens = Token.objects.filter(
        booking_date__range=[
            report.start_date,
            report.end_date
        ]
    )

    if report.department:

        tokens = tokens.filter(
            department=report.department
        )

    context = {

        'report': report,

        'tokens': tokens.select_related(
            'user',
            'department',
            'service',
            'counter'
        ).order_by('booking_date', 'booking_time'),

    }

    return render(
        request,
        'ADMIN/view_report.html',
        context
    )


# ==========================================
# 51. DOWNLOAD REPORT - CSV / EXCEL
# ==========================================

def download_report(request, report_id):

    if not check_admin(request):
        return redirect('/login')

    report = get_object_or_404(
        Report,
        id=report_id
    )

    tokens = Token.objects.filter(
        booking_date__range=[
            report.start_date,
            report.end_date
        ]
    ).select_related(
        'user',
        'department',
        'service',
        'counter'
    )

    if report.department:

        tokens = tokens.filter(
            department=report.department
        )

    response = HttpResponse(
        content_type='text/csv'
    )

    response['Content-Disposition'] = (
        f'attachment; filename="hospital_report_{report.id}.csv"'
    )

    writer = csv.writer(response)

    writer.writerow([
        'Token Number',
        'Patient Name',
        'Phone',
        'Department',
        'Service',
        'Counter',
        'Booking Date',
        'Booking Time',
        'Status',
        'Predicted Waiting Time',
        'Actual Waiting Time'
    ])

    for token in tokens:

        writer.writerow([

            token.token_number,

            token.user.name,

            token.user.phone,

            token.department.name,

            token.service.name,

            token.counter.counter_name if token.counter else '',

            token.booking_date,

            token.booking_time,

            token.status,

            token.predicted_waiting_time,

            token.actual_waiting_time

        ])

    return response


# ==========================================
# 52. VIEW ALL REPORTS - ADMIN
# ==========================================

def view_reports(request):

    if not check_admin(request):
        return redirect('/login')

    reports = Report.objects.select_related(
        'department'
    ).order_by('-generated_at')

    return render(
        request,
        'ADMIN/view_reports.html',
        {'reports': reports}
    )


# ==========================================
# 53. DELETE REPORT - ADMIN
# ==========================================

def delete_report(request, report_id):

    if not check_admin(request):
        return redirect('/login')

    report = get_object_or_404(
        Report,
        id=report_id
    )

    if request.method == 'POST':

        report.delete()

        messages.success(request, 'Report deleted successfully.')

    return redirect('/view_reports')


# ==========================================
# 54. AJAX POLLING APIS (LIVE QUEUE & ALERTS)
# ==========================================

def api_user_notifications_poll(request):

    if not check_user(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    user = get_user_profile(request)

    unread_qs = Notification.objects.filter(
        user=user,
        is_read=False
    ).order_by('-sent_at')

    items = [
        {
            'id': n.id,
            'title': n.title,
            'message': n.message,
            'type': n.notification_type,
            'sent_at': timezone.localtime(n.sent_at).strftime('%Y-%m-%d %H:%M:%S'),
        }
        for n in unread_qs[:10]
    ]

    return JsonResponse({
        'unread_count': unread_qs.count(),
        'notifications': items,
    })


def api_user_queue_status(request, token_id):

    if not check_user(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    user = get_user_profile(request)

    token = get_object_or_404(
        Token.objects.select_related('department', 'service', 'counter'),
        id=token_id,
        user=user
    )

    current_serving = Token.objects.filter(
        department=token.department,
        booking_date=token.booking_date,
        status='serving'
    ).first()

    waiting_count = Token.objects.filter(
        department=token.department,
        booking_date=token.booking_date,
        status='waiting'
    ).count()

    return JsonResponse({
        'token_number': token.token_number,
        'status': token.status,
        'queue_position': token.queue_position,
        'patients_ahead': get_patients_ahead(token),
        'waiting_count': waiting_count,
        'predicted_waiting_time': token.predicted_waiting_time or 0,
        'current_serving': current_serving.token_number if current_serving else None,
        'counter_name': token.counter.counter_name if token.counter else 'Pending',
    })


def api_admin_department_queue(request, department_id):

    if not check_admin(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    department = get_object_or_404(Department, id=department_id)
    today = timezone.localdate()

    waiting_tokens = Token.objects.filter(
        department=department,
        booking_date=today,
        status='waiting'
    ).select_related('user', 'service', 'counter').order_by('booking_time', 'id')

    serving_tokens = Token.objects.filter(
        department=department,
        booking_date=today,
        status='serving'
    ).select_related('user', 'counter', 'service')

    completed_count = Token.objects.filter(
        department=department,
        booking_date=today,
        status='completed'
    ).count()

    return JsonResponse({
        'waiting_count': waiting_tokens.count(),
        'serving_count': serving_tokens.count(),
        'completed_count': completed_count,
        'serving_tokens': [
            {
                'id': t.id,
                'token_number': t.token_number,
                'patient_name': t.user.name,
                'counter_name': t.counter.counter_name if t.counter else '—',
            }
            for t in serving_tokens
        ],
        'waiting_tokens': [
            {
                'id': t.id,
                'queue_position': t.queue_position,
                'token_number': t.token_number,
                'patient_name': t.user.name,
                'service_name': t.service.name,
                'counter_id': t.counter_id,
            }
            for t in waiting_tokens
        ],
    })


def api_admin_crowd_status(request):

    if not check_admin(request):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    today = timezone.localdate()

    departments = Department.objects.annotate(
        waiting_count=Count(
            'tokens',
            filter=Q(tokens__booking_date=today, tokens__status='waiting')
        ),
        serving_count=Count(
            'tokens',
            filter=Q(tokens__booking_date=today, tokens__status='serving')
        ),
        active_counter_count=Count(
            'counters',
            filter=Q(counters__status='active')
        )
    )

    data = []
    for d in departments:
        if d.waiting_count >= 50:
            level = 'high'
        elif d.waiting_count >= 20:
            level = 'medium'
        else:
            level = 'low'
        data.append({
            'id': d.id,
            'name': d.name,
            'waiting_count': d.waiting_count,
            'serving_count': d.serving_count,
            'active_counter_count': d.active_counter_count,
            'crowd_level': level,
        })

    return JsonResponse({'departments': data})

