from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator, MaxValueValidator


# ==========================================
# LOGIN
# ==========================================

class Login(AbstractUser):

    user_type = models.CharField(max_length=50, blank=True)

    # Do not store actual passwords in this field.
    view_pass = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return self.username


# ==========================================
# USER REGISTRATION
# ==========================================

class UserRegistration(models.Model):

    login = models.OneToOneField(
        Login,
        on_delete=models.CASCADE,
        related_name='user_profile'
    )

    name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=15)
    address = models.TextField(blank=True)

    age = models.IntegerField(null=True, blank=True)
    gender = models.CharField(max_length=20, blank=True)

    profile_image = models.ImageField(
        upload_to='patient_profiles/',
        blank=True,
        null=True
    )

    notification_enabled = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

# ==========================================
# DEPARTMENT
# ==========================================

class Department(models.Model):

    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
    ]

    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)

    location = models.CharField(max_length=200, blank=True)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='active'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


# ==========================================
# SERVICE
# ==========================================

class Service(models.Model):

    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
    ]

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name='services'
    )

    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)

    estimated_duration = models.IntegerField(
        default=15,
        validators=[MinValueValidator(1)]
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='active'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


# ==========================================
# COUNTER
# ==========================================

class Counter(models.Model):

    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
        ('maintenance', 'Maintenance'),
    ]

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name='counters'
    )

    counter_number = models.CharField(max_length=50)
    counter_name = models.CharField(max_length=100)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='active'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('department', 'counter_number')

    def __str__(self):
        return f"{self.department.name} - {self.counter_name}"


# ==========================================
# DIGITAL TOKEN
# ==========================================

class Token(models.Model):

    STATUS_CHOICES = [
        ('waiting', 'Waiting'),
        ('serving', 'Serving'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
        ('skipped', 'Skipped'),
    ]

    user = models.ForeignKey(
        UserRegistration,
        on_delete=models.CASCADE,
        related_name='tokens'
    )

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name='tokens'
    )

    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name='tokens'
    )

    counter = models.ForeignKey(
        Counter,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='tokens'
    )

    token_number = models.CharField(max_length=50)

    booking_date = models.DateField(auto_now_add=True)
    booking_time = models.TimeField(auto_now_add=True)

    called_time = models.DateTimeField(null=True, blank=True)
    completed_time = models.DateTimeField(null=True, blank=True)

    queue_position = models.IntegerField(default=0)

    predicted_waiting_time = models.FloatField(
        null=True,
        blank=True
    )

    actual_waiting_time = models.FloatField(
        null=True,
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='waiting'
    )

    cancellation_reason = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['booking_date', 'booking_time']

    def __str__(self):
        return f"{self.token_number} - {self.user.name}"

# ==========================================
# PATIENT DOCUMENT
# ==========================================

class PatientDocument(models.Model):

    token = models.ForeignKey(
        Token,
        on_delete=models.CASCADE,
        related_name='documents'
    )

    document_title = models.CharField(max_length=150)

    document = models.FileField(
        upload_to='patient_documents/'
    )

    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.document_title

# ==========================================
# QUEUE HISTORY
# ==========================================

class QueueHistory(models.Model):

    ACTION_CHOICES = [
        ('generated', 'Token Generated'),
        ('called', 'Token Called'),
        ('serving', 'Serving'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
        ('skipped', 'Skipped'),
        ('reassigned', 'Counter Reassigned'),
    ]

    token = models.ForeignKey(
        Token,
        on_delete=models.CASCADE,
        related_name='queue_history'
    )

    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES
    )

    previous_position = models.IntegerField(
        null=True,
        blank=True
    )

    current_position = models.IntegerField(
        null=True,
        blank=True
    )

    counter = models.ForeignKey(
        Counter,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='queue_history'
    )

    remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.token.token_number} - {self.action}"


# ==========================================
# NOTIFICATION
# ==========================================

class Notification(models.Model):

    NOTIFICATION_TYPE_CHOICES = [
        ('15_ahead', '15 Tokens Ahead'),
        ('10_ahead', '10 Tokens Ahead'),
        ('4_ahead', '4 Tokens Ahead'),
        ('2_ahead', '2 Tokens Ahead'),
        ('token_called', 'Token Called'),
        ('cancelled', 'Token Cancelled'),
        ('counter_change', 'Counter Changed'),
        ('general', 'General Notification'),
    ]

    user = models.ForeignKey(
        UserRegistration,
        on_delete=models.CASCADE,
        related_name='notifications'
    )

    token = models.ForeignKey(
        Token,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notifications'
    )

    notification_type = models.CharField(
        max_length=30,
        choices=NOTIFICATION_TYPE_CHOICES
    )

    title = models.CharField(max_length=200)
    message = models.TextField()

    is_read = models.BooleanField(default=False)

    sent_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


# ==========================================
# WAITING TIME PREDICTION
# ==========================================

class PredictionHistory(models.Model):

    token = models.ForeignKey(
        Token,
        on_delete=models.CASCADE,
        related_name='predictions'
    )

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name='predictions'
    )

    queue_position = models.IntegerField(default=0)

    patients_ahead = models.IntegerField(default=0)

    active_counters = models.IntegerField(default=0)

    average_service_duration = models.FloatField(default=0)

    predicted_waiting_time = models.FloatField()

    actual_waiting_time = models.FloatField(
        null=True,
        blank=True
    )

    prediction_date = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.token.token_number} - {self.predicted_waiting_time} minutes"


# ==========================================
# CROWD LEVEL HISTORY
# ==========================================

class CrowdHistory(models.Model):

    CROWD_LEVEL_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
    ]

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name='crowd_history'
    )

    total_waiting = models.IntegerField(default=0)

    active_counters = models.IntegerField(default=0)

    crowd_level = models.CharField(
        max_length=20,
        choices=CROWD_LEVEL_CHOICES
    )

    predicted_crowd_level = models.CharField(
        max_length=20,
        choices=CROWD_LEVEL_CHOICES,
        blank=True
    )

    recorded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.department.name} - {self.crowd_level}"


# ==========================================
# REPORT
# ==========================================

class Report(models.Model):

    REPORT_TYPE_CHOICES = [
        ('daily', 'Daily Report'),
        ('weekly', 'Weekly Report'),
        ('monthly', 'Monthly Report'),
        ('department', 'Department Report'),
        ('counter', 'Counter Report'),
        ('patient', 'Patient Report'),
        ('queue', 'Queue Report'),
        ('prediction', 'Prediction Report'),
        ('crowd', 'Crowd Report'),
    ]

    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reports'
    )

    report_type = models.CharField(
        max_length=30,
        choices=REPORT_TYPE_CHOICES
    )

    title = models.CharField(max_length=200)

    start_date = models.DateField()
    end_date = models.DateField()

    total_tokens = models.IntegerField(default=0)

    completed_tokens = models.IntegerField(default=0)

    cancelled_tokens = models.IntegerField(default=0)

    average_waiting_time = models.FloatField(default=0)

    report_file = models.FileField(
        upload_to='hospital_reports/',
        blank=True,
        null=True
    )

    generated_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title
