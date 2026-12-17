from django.contrib import admin
from django.urls import path
from django.conf import settings
from django.conf.urls.static import static
from myapp import views

urlpatterns = [
    path('admin/', admin.site.urls),

    # Public & Auth
    path('', views.home, name='home'),
    path('login', views.login, name='login'),
    path('logout', views.logout, name='logout'),
    path('user_registration', views.user_registration, name='user_registration'),

    # Dashboards & Profile
    path('admin_home', views.admin_home, name='admin_home'),
    path('user_home', views.user_home, name='user_home'),
    path('user_profile', views.user_profile, name='user_profile'),

    # Departments
    path('view_departments', views.view_departments, name='view_departments'),
    path('add_department', views.add_department, name='add_department'),
    path('update_department/<int:department_id>', views.update_department, name='update_department'),
    path('delete_department/<int:department_id>', views.delete_department, name='delete_department'),
    path('user_view_departments', views.user_view_departments, name='user_view_departments'),

    # Services
    path('view_services', views.view_services, name='view_services'),
    path('add_service', views.add_service, name='add_service'),
    path('update_service/<int:service_id>', views.update_service, name='update_service'),
    path('delete_service/<int:service_id>', views.delete_service, name='delete_service'),

    # Counters
    path('view_counters', views.view_counters, name='view_counters'),
    path('add_counter', views.add_counter, name='add_counter'),
    path('update_counter/<int:counter_id>', views.update_counter, name='update_counter'),
    path('delete_counter/<int:counter_id>', views.delete_counter, name='delete_counter'),

    # User Tokens & Queue
    path('generate_token', views.generate_token, name='generate_token'),
    path('get_department_services', views.get_department_services, name='get_department_services'),
    path('token_details/<int:token_id>', views.token_details, name='token_details'),
    path('user_view_tokens', views.user_view_tokens, name='user_view_tokens'),
    path('cancel_token/<int:token_id>', views.cancel_token, name='cancel_token'),
    path('user_booking_history', views.user_booking_history, name='user_booking_history'),
    path('user_queue_status/<int:token_id>', views.user_queue_status, name='user_queue_status'),

    # Admin Queue Control
    path('view_tokens_admin', views.view_tokens_admin, name='view_tokens_admin'),
    path('department_queue/<int:department_id>', views.department_queue, name='department_queue'),
    path('call_next_token/<int:counter_id>', views.call_next_token, name='call_next_token'),
    path('complete_token/<int:token_id>', views.complete_token, name='complete_token'),
    path('skip_token/<int:token_id>', views.skip_token, name='skip_token'),
    path('reassign_token_counter/<int:token_id>', views.reassign_token_counter, name='reassign_token_counter'),

    # Notifications
    path('user_notifications', views.user_notifications, name='user_notifications'),
    path('mark_notification_read/<int:notification_id>', views.mark_notification_read, name='mark_notification_read'),
    path('mark_all_notifications_read', views.mark_all_notifications_read, name='mark_all_notifications_read'),
    path('notification_settings', views.notification_settings, name='notification_settings'),

    # Patients & History
    path('view_patients', views.view_patients, name='view_patients'),
    path('patient_details/<int:patient_id>', views.patient_details, name='patient_details'),
    path('view_queue_history', views.view_queue_history, name='view_queue_history'),

    # Analytics & Crowd
    path('admin_analytics', views.admin_analytics, name='admin_analytics'),
    path('department_analytics/<int:department_id>', views.department_analytics, name='department_analytics'),
    path('daily_analytics', views.daily_analytics, name='daily_analytics'),
    path('weekly_analytics', views.weekly_analytics, name='weekly_analytics'),
    path('monthly_analytics', views.monthly_analytics, name='monthly_analytics'),
    path('crowd_monitoring', views.crowd_monitoring, name='crowd_monitoring'),
    path('crowd_history', views.crowd_history, name='crowd_history'),
    path('prediction_history', views.prediction_history, name='prediction_history'),

    # Reports
    path('generate_report', views.generate_report, name='generate_report'),
    path('view_report/<int:report_id>', views.view_report, name='view_report'),
    path('download_report/<int:report_id>', views.download_report, name='download_report'),
    path('view_reports', views.view_reports, name='view_reports'),
    path('delete_report/<int:report_id>', views.delete_report, name='delete_report'),

    # AJAX Live Polling APIs
    path('api/user_notifications_poll', views.api_user_notifications_poll, name='api_user_notifications_poll'),
    path('api/user_queue_status/<int:token_id>', views.api_user_queue_status, name='api_user_queue_status'),
    path('api/admin_department_queue/<int:department_id>', views.api_admin_department_queue, name='api_admin_department_queue'),
    path('api/admin_crowd_status', views.api_admin_crowd_status, name='api_admin_crowd_status'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
