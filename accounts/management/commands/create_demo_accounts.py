from django.core.management.base import BaseCommand
from django.db import transaction
from django.contrib.auth import get_user_model

from accounts.models import School, Department


class Command(BaseCommand):
    help = "Reset demo accounts and create university hierarchy."

    @transaction.atomic
    def handle(self, *args, **options):

        User = get_user_model()

        self.stdout.write(
            self.style.WARNING(
                "Deleting existing user accounts..."
            )
        )

        User.objects.all().delete()

        self.stdout.write(
            self.style.SUCCESS(
                "All existing user accounts deleted."
            )
        )

        school, _ = School.objects.get_or_create(
            code="SCSE",
            defaults={
                "name": (
                    "School of Computer Science "
                    "and Engineering"
                ),
            },
        )

        department, _ = Department.objects.get_or_create(
            school=school,
            code="CSE",
            defaults={
                "name": (
                    "Computer Science and Engineering"
                ),
            },
        )

        accounts = [
            {
                "username": "student",
                "email": "student@demo.com",
                "password": "Student@123",
                "role": User.Role.STUDENT,
                "school": school,
                "department": department,
                "program": "B.Tech Computer Science and Engineering",
                "year": 3,
                "semester": 5,
                "batch": 2024,
            },
            {
                "username": "faculty",
                "email": "faculty@demo.com",
                "password": "Faculty@123",
                "role": User.Role.FACULTY,
                "school": school,
                "department": department,
                "program": None,
                "year": None,
                "semester": None,
                "batch": None,
            },
            {
                "username": "hod",
                "email": "hod@demo.com",
                "password": "HOD@123",
                "role": User.Role.HOD,
                "school": school,
                "department": department,
                "program": None,
                "year": None,
                "semester": None,
                "batch": None,
            },
            {
                "username": "hos",
                "email": "hos@demo.com",
                "password": "HOS@123",
                "role": User.Role.HOS,
                "school": school,
                "department": None,
                "program": None,
                "year": None,
                "semester": None,
                "batch": None,
            },
            {
                "username": "admin",
                "email": "admin@demo.com",
                "password": "Admin@123",
                "role": User.Role.ADMIN,
                "school": None,
                "department": None,
                "program": None,
                "year": None,
                "semester": None,
                "batch": None,
                "is_staff": True,
                "is_superuser": True,
            },
        ]

        self.stdout.write("")
        self.stdout.write(
            self.style.WARNING(
                "Creating demo accounts..."
            )
        )

        for data in accounts:

            username = data.pop("username")
            password = data.pop("password")

            user = User.objects.create(
                username=username,
                **data,
            )

            user.set_password(password)
            user.save()

            self.stdout.write(
                self.style.SUCCESS(
                    f"Created: {username}"
                )
            )

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                "Demo accounts are ready."
            )
        )

        self.stdout.write("")
        self.stdout.write("Accounts:")
        self.stdout.write(
            "  student  / Student@123"
        )
        self.stdout.write(
            "  faculty  / Faculty@123"
        )
        self.stdout.write(
            "  hod      / HOD@123"
        )
        self.stdout.write(
            "  hos      / HOS@123"
        )
        self.stdout.write(
            "  admin    / Admin@123"
        )