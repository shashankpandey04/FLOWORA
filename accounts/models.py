from django.contrib.auth.models import AbstractUser
from django.db import models


class School(models.Model):

    name = models.CharField(
        max_length=200,
        unique=True,
    )

    code = models.CharField(
        max_length=30,
        unique=True,
    )

    is_active = models.BooleanField(
        default=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    def __str__(self):
        return f"{self.name} ({self.code})"


class Department(models.Model):

    school = models.ForeignKey(
        School,
        on_delete=models.PROTECT,
        related_name="departments",
    )

    name = models.CharField(
        max_length=200,
    )

    code = models.CharField(
        max_length=30,
    )

    is_active = models.BooleanField(
        default=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:

        ordering = ["name"]

        constraints = [
            models.UniqueConstraint(
                fields=["school", "code"],
                name="unique_department_code_per_school",
            ),
            models.UniqueConstraint(
                fields=["school", "name"],
                name="unique_department_name_per_school",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"


class User(AbstractUser):

    class Role(models.TextChoices):

        STUDENT = "STUDENT", "Student"
        FACULTY = "FACULTY", "Faculty"
        HOD = "HOD", "Head of Department"
        HOS = "HOS", "Head of School"
        ADMIN = "ADMIN", "Administrator"

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.STUDENT,
    )

    school = models.ForeignKey(
        School,
        on_delete=models.PROTECT,
        related_name="users",
        null=True,
        blank=True,
        help_text=(
            "School this user belongs to. "
            "Used primarily for HOS users."
        ),
    )

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="users",
        null=True,
        blank=True,
        help_text="Department this user belongs to.",
    )

    program = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        help_text="Academic program the user belongs to.",
    )

    year = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Current academic year.",
    )

    semester = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Current academic semester.",
    )

    batch = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Admission batch year.",
    )

    def __str__(self):
        return self.username