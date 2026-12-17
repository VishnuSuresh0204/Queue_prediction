import os
import random
import joblib
import numpy as np
from django.core.management.base import BaseCommand
from sklearn.ensemble import RandomForestRegressor

from myapp.models import Token, Counter, Department


class Command(BaseCommand):
    help = (
        "Train the Scikit-learn waiting-time prediction model using real completed "
        "tokens when available, or simulated queue data to bootstrap."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--min-real-samples',
            type=int,
            default=20,
            help='Minimum completed token records with actual_waiting_time before training on real data only.',
        )
        parser.add_argument(
            '--sim-samples',
            type=int,
            default=600,
            help='Number of simulated queue samples to generate when real data is insufficient.',
        )

    def handle(self, *args, **options):
        min_real = options['min_real_samples']
        sim_samples = options['sim_samples']

        completed_tokens = list(
            Token.objects.filter(
                actual_waiting_time__isnull=False,
                status__in=['serving', 'completed'],
            ).select_related('department', 'service')
        )

        X_rows = []
        y_vals = []
        used_simulated = False

        if len(completed_tokens) >= min_real:
            for t in completed_tokens:
                active_counters = max(
                    1,
                    Counter.objects.filter(department=t.department, status='active').count(),
                )
                pos = max(1, t.queue_position or 1)
                ahead = max(0, pos - 1)
                duration = t.service.estimated_duration if t.service else 15
                hour = t.booking_time.hour if t.booking_time else 10
                weekday = t.booking_date.weekday() if t.booking_date else 0
                X_rows.append([pos, ahead, active_counters, duration, t.department_id, hour, weekday])
                y_vals.append(float(t.actual_waiting_time))
            self.stdout.write(
                self.style.SUCCESS(f"Training model on {len(X_rows)} real completed token records.")
            )
        else:
            used_simulated = True
            dept_ids = list(Department.objects.values_list('id', flat=True)) or [1, 2, 3, 4]
            rng = random.Random(42)
            for _ in range(sim_samples):
                pos = rng.randint(1, 35)
                ahead = max(0, pos - 1)
                active_counters = rng.randint(1, 4)
                duration = rng.choice([10, 12, 15, 20, 25, 30])
                dept_id = rng.choice(dept_ids)
                hour = rng.randint(8, 19)
                weekday = rng.randint(0, 6)

                # Peak-hour congestion factor + realistic service variance
                peak_factor = 1.18 if 9 <= hour <= 12 or 16 <= hour <= 18 else 1.0
                base_wait = (ahead * duration / active_counters) * peak_factor
                noise = rng.uniform(-0.12, 0.15) * max(5.0, base_wait)
                wait_time = max(0.0, round(base_wait + noise, 2))

                X_rows.append([pos, ahead, active_counters, duration, dept_id, hour, weekday])
                y_vals.append(wait_time)

            self.stdout.write(
                self.style.WARNING(
                    f"Only {len(completed_tokens)} real records found (< {min_real}). "
                    f"Bootstrapping model with {sim_samples} simulated queue samples."
                )
            )

        X = np.array(X_rows, dtype=float)
        y = np.array(y_vals, dtype=float)

        model = RandomForestRegressor(n_estimators=120, max_depth=10, random_state=42)
        model.fit(X, y)

        model_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            'ml_models',
        )
        os.makedirs(model_dir, exist_ok=True)
        model_path = os.path.join(model_dir, 'waiting_time_model.pkl')
        joblib.dump(model, model_path)

        source_label = "simulated bootstrap data" if used_simulated else "real hospital data"
        self.stdout.write(
            self.style.SUCCESS(f"Saved waiting_time_model.pkl ({source_label}) -> {model_path}")
        )
