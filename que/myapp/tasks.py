
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.core.mail import send_mail
from django.conf import settings

from datetime import timedelta

from .models import (
    Token,
    Notification,
    Department,
    Counter,
    CrowdHistory
)


REMINDERS = [
    (15, "notified_15_ahead", "15_ahead"),
    (10, "notified_10_ahead", "10_ahead"),
    (4, "notified_4_ahead", "4_ahead"),
    (2, "notified_2_ahead", "2_ahead"),
]


def get_patients_ahead(token):

    previous_tokens = Token.objects.filter(
        department=token.department,
        booking_date=token.booking_date,
        status__in=["waiting", "serving"]
    ).filter(
        Q(booking_time__lt=token.booking_time) |
        Q(
            booking_time=token.booking_time,
            id__lt=token.id
        )
    )

    return previous_tokens.count()


def create_queue_notification(
    token,
    notification_type,
    title,
    message
):

    patient = token.user

    if not patient.notification_enabled:
        return None

    notification, created = Notification.objects.get_or_create(
        user=patient,
        token=token,
        notification_type=notification_type,
        defaults={
            "title": title,
            "message": message
        }
    )

    if created:

        # Send email if an email address is available.
        email = getattr(patient, "email", None)

        if email:
            try:
                send_mail(
                    subject=title,
                    message=message,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[email],
                    fail_silently=True
                )
            except Exception:
                pass

    return notification


def check_queue_notifications():

    today = timezone.localdate()

    waiting_tokens = Token.objects.filter(
        booking_date=today,
        status="waiting"
    ).select_related(
        "user",
        "department"
    ).order_by(
        "booking_time",
        "id"
    )

    processed = 0

    for token in waiting_tokens:

        with transaction.atomic():

            token = Token.objects.select_for_update().get(
                id=token.id
            )

            if token.status != "waiting":
                continue

            if not token.user.notification_enabled:
                continue

            patients_ahead = get_patients_ahead(token)

            selected = None

            for threshold, flag, notification_type in REMINDERS:

                if (
                    patients_ahead <= threshold
                    and not getattr(token, flag)
                ):
                    selected = (
                        threshold,
                        flag,
                        notification_type
                    )
                    break

            if not selected:
                continue

            threshold, selected_flag, notification_type = selected

            message = (
                f"Your token {token.token_number} is approaching. "
                f"{patients_ahead} patient(s) are ahead of you."
            )

            create_queue_notification(
                token=token,
                notification_type=notification_type,
                title=f"{threshold} Patients Ahead",
                message=message
            )

            # Mark the selected and higher thresholds as processed.
            for reminder_threshold, flag, reminder_type in REMINDERS:

                if reminder_threshold >= threshold:
                    setattr(token, flag, True)

            token.save(update_fields=[
                "notified_15_ahead",
                "notified_10_ahead",
                "notified_4_ahead",
                "notified_2_ahead"
            ])

            processed += 1

    return processed


def notify_token_called(token):

    return create_queue_notification(
        token=token,
        notification_type="token_called",
        title="Your Token Has Been Called",
        message=(
            f"Your token {token.token_number} has been called. "
            "Please proceed to your assigned counter."
        )
    )
