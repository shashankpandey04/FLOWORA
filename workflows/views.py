from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.http import HttpResponseForbidden, request

from .models import (
    Application,
    ApplicationEligibilityRule,
    ApplicationField,
    ApprovalPolicy,
    WorkflowAction,
    WorkflowRequest,
    WorkflowRequestFile,
    WorkflowTransition,
    move_request,
)
from .services import generate_workflow
from accounts.models import Department, User


# ---------------------------------------------------------------------------
# Scope helpers
# ---------------------------------------------------------------------------

def is_admin(user):
    return user.role == user.Role.ADMIN


def is_manager(user):
    return user.role in [
        user.Role.FACULTY,
        user.Role.HOD,
        user.Role.HOS,
        user.Role.ADMIN,
    ]


def scoped_applications(user):
    """
    Return applications visible/manageable by the user's organisational scope.

    ADMIN   -> all applications
    HOS     -> applications belonging to departments in their school
    HOD     -> applications belonging to their department
    FACULTY -> applications belonging to their department
    STUDENT -> applications belonging to their department
    """

    queryset = Application.objects.all()

    if is_admin(user):
        return queryset

    if user.role == user.Role.HOS:
        if not user.school_id:
            return queryset.none()

        return queryset.filter(
            department__school_id=user.school_id,
        )

    if user.role in [
        user.Role.FACULTY,
        user.Role.HOD,
        user.Role.STUDENT,
    ]:
        if not user.department_id:
            return queryset.none()

        return queryset.filter(
            department_id=user.department_id,
        )

    return queryset.none()


def can_manage_application(user, application):
    """
    Check whether a user can administer an application inside their scope.
    """

    if not is_manager(user):
        return False

    if is_admin(user):
        return True

    if user.role == user.Role.HOS:
        return (
            user.school_id is not None
            and application.department_id is not None
            and application.department.school_id == user.school_id
        )

    return (
        user.department_id is not None
        and application.department_id == user.department_id
    )


def can_review_request(user, workflow_request):
    if not user.is_authenticated:
        return False

    if user.role == user.Role.ADMIN:
        return True

    current_step = workflow_request.current_step

    if current_step is None:
        return False

    if user.role != current_step.assigned_role:
        return False

    application = workflow_request.workflow.application

    if user.role in [
        user.Role.FACULTY,
        user.Role.HOD,
    ]:
        return (
            user.department_id is not None
            and application.department_id == user.department_id
        )

    if user.role == user.Role.HOS:
        return (
            user.school_id is not None
            and application.department_id is not None
            and application.department.school_id == user.school_id
        )

    return False


def available_departments(user):
    """
    Departments a user is allowed to assign an application to.

    ADMIN -> every department
    HOS   -> departments inside their school
    HOD/FACULTY -> only their own department
    """

    from accounts.models import Department

    if is_admin(user):
        return Department.objects.filter(
            is_active=True,
        ).select_related("school").order_by(
            "school__name",
            "name",
        )

    if user.role == user.Role.HOS:
        if not user.school_id:
            return Department.objects.none()

        return Department.objects.filter(
            school_id=user.school_id,
            is_active=True,
        ).select_related("school").order_by("name")

    if user.role in [
        user.Role.FACULTY,
        user.Role.HOD,
    ]:
        if not user.department_id:
            return Department.objects.none()

        return Department.objects.filter(
            id=user.department_id,
            is_active=True,
        ).select_related("school")

    return Department.objects.none()


def resolve_application_department(request, user, current_department_id=None):
    """
    Resolve the department for an application create/edit operation.

    Admin/HOS can choose a department through department_id.
    Faculty/HOD are forced to their own department.
    """

    if user.role in [
        user.Role.FACULTY,
        user.Role.HOD,
    ]:
        if not user.department_id:
            raise PermissionDenied

        return user.department_id

    if user.role == user.Role.HOS:
        if not user.school_id:
            raise PermissionDenied

        department_id = request.POST.get(
            "department_id",
            current_department_id,
        )

        if not department_id:
            return None

        department = get_object_or_404(
            available_departments(user),
            id=department_id,
        )

        return department.id

    if is_admin(user):
        department_id = request.POST.get(
            "department_id",
            current_department_id,
        )

        if not department_id:
            return None

        department = get_object_or_404(
            available_departments(user),
            id=department_id,
        )

        return department.id

    raise PermissionDenied

def is_user_eligible(
    user,
    application,
):
    rules = application.eligibility_rules.all()

    user_values = {
        ApplicationEligibilityRule.Field.ROLE:
            user.role,

        ApplicationEligibilityRule.Field.DEPARTMENT:
            str(user.department_id)
            if user.department_id
            else "",

        ApplicationEligibilityRule.Field.PROGRAM:
            user.program or "",

        ApplicationEligibilityRule.Field.YEAR:
            str(user.year)
            if user.year is not None
            else "",

        ApplicationEligibilityRule.Field.SEMESTER:
            str(user.semester)
            if user.semester is not None
            else "",

        ApplicationEligibilityRule.Field.BATCH:
            str(user.batch)
            if user.batch is not None
            else "",
    }

    for rule in rules:

        user_value = user_values.get(
            rule.field,
            "",
        )

        rule_values = [
            value.strip()
            for value in rule.value.split(",")
            if value.strip()
        ]

        if rule.operator == (
            ApplicationEligibilityRule.Operator.EQUALS
        ):

            if user_value != rule.value.strip():
                return False


        elif rule.operator == (
            ApplicationEligibilityRule.Operator.NOT_EQUALS
        ):

            if user_value == rule.value.strip():
                return False


        elif rule.operator == (
            ApplicationEligibilityRule.Operator.IN
        ):

            if user_value not in rule_values:
                return False


        elif rule.operator == (
            ApplicationEligibilityRule.Operator.NOT_IN
        ):

            if user_value in rule_values:
                return False


    return True

# ---------------------------------------------------------------------------
# Student-facing application views
# ---------------------------------------------------------------------------
@login_required
def application_list(request):
    user = request.user

    applications = (
        scoped_applications(user)
        .filter(
            is_active=True,
            workflow__is_active=True,
        )
        .prefetch_related(
            "fields",
            "eligibility_rules",
        )
        .select_related(
            "department",
            "department__school",
        )
    )

    eligible_applications = [
        application
        for application in applications
        if is_user_eligible(user, application)
    ]

    return render(
        request,
        "workflows/application_list.html",
        {
            "applications": eligible_applications,
        },
    )


@login_required
def application_detail(request, application_id):
    application = get_object_or_404(
        scoped_applications(request.user)
        .select_related(
            "workflow",
            "department",
            "department__school",
        )
        .prefetch_related(
            "fields",
            "eligibility_rules",
        ),
        id=application_id,
        is_active=True,
    )

    workflow = getattr(application, "workflow", None)

    if workflow is None or not workflow.is_active:
        messages.error(
            request,
            "This application is currently unavailable.",
        )
        return redirect("workflows:application_list")

    if not is_user_eligible(
        request.user,
        application,
    ):
        messages.error(
            request,
            "You are not eligible to submit this application.",
        )

        return redirect(
            "workflows:application_list"
        )

    fields = application.fields.all()

    start_step = (
        workflow.steps
        .order_by("order")
        .first()
    )

    if start_step is None:
        messages.error(
            request,
            "This application does not have a valid approval workflow.",
        )
        return redirect("workflows:application_list")

    if request.method == "POST":
        submitted_data = {}
        uploaded_files = []

        for field in fields:

            if field.field_type == ApplicationField.FieldType.FILE:
                value = request.FILES.get(field.name)

                if field.is_required and not value:
                    messages.error(
                        request,
                        f"{field.label} is required.",
                    )

                    return render(
                        request,
                        "workflows/application_detail.html",
                        {
                            "application": application,
                            "workflow": workflow,
                            "fields": fields,
                            "start_step": start_step,
                        },
                    )

                if value:
                    uploaded_files.append(
                        (field.name, value)
                    )

                continue

            if field.field_type == ApplicationField.FieldType.CHECKBOX:
                value = field.name in request.POST
            else:
                value = request.POST.get(
                    field.name,
                    "",
                ).strip()

            if field.is_required and value in ["", False]:
                messages.error(
                    request,
                    f"{field.label} is required.",
                )

                return render(
                    request,
                    "workflows/application_detail.html",
                    {
                        "application": application,
                        "workflow": workflow,
                        "fields": fields,
                        "start_step": start_step,
                    },
                )

            submitted_data[field.name] = value

        workflow_request = WorkflowRequest.objects.create(
            workflow=workflow,
            submitted_by=request.user,
            form_data=submitted_data,
            current_step=start_step,
            status=WorkflowRequest.Status.IN_PROGRESS,
        )

        for field_name, uploaded_file in uploaded_files:
            WorkflowRequestFile.objects.create(
                request=workflow_request,
                field_name=field_name,
                file=uploaded_file,
            )

        WorkflowAction.objects.create(
            request=workflow_request,
            performed_by=request.user,
            action=WorkflowAction.Action.SUBMIT,
            from_step=None,
            to_step=start_step,
            comment="Application submitted.",
        )

        messages.success(
            request,
            f"Application submitted successfully. "
            f"Request #{workflow_request.id}.",
        )

        return redirect(
            "workflows:request_detail",
            request_id=workflow_request.id,
        )

    return render(
        request,
        "workflows/application_detail.html",
        {
            "application": application,
            "workflow": workflow,
            "fields": fields,
            "start_step": start_step,
        },
    )


# ---------------------------------------------------------------------------
# Request / workflow views
# ---------------------------------------------------------------------------

@login_required
def request_detail(request, request_id):
    workflow_request = get_object_or_404(
        WorkflowRequest.objects
        .select_related(
            "workflow",
            "workflow__application",
            "workflow__application__department",
            "workflow__application__department__school",
            "submitted_by",
            "current_step",
        )
        .prefetch_related(
            "workflow__application__fields",
            "current_step__transitions",
            "actions__performed_by",
            "actions__from_step",
            "actions__to_step",
            "files",
        ),
        id=request_id,
    )

    is_owner = request.user == workflow_request.submitted_by
    is_reviewer = can_review_request(
        request.user,
        workflow_request,
    )

    if not (is_owner or is_reviewer):
        raise PermissionDenied

    field_map = {
        field.name: field.label
        for field
        in workflow_request.workflow.application.fields.all()
    }

    file_field_map = {
        field.name: field.label
        for field
        in workflow_request.workflow.application.fields.all()
    }

    return render(
        request,
        "workflows/request_detail.html",
        {
            "workflow_request": workflow_request,
            "field_map": field_map,
            "file_field_map": file_field_map,
        },
    )


@login_required
def execute_transition(request, request_id, transition_id):
    if request.method != "POST":
        return HttpResponseForbidden()

    workflow_request = get_object_or_404(
        WorkflowRequest.objects.select_related(
            "workflow",
            "workflow__application",
            "workflow__application__department",
            "workflow__application__department__school",
            "current_step",
        ),
        id=request_id,
    )

    if workflow_request.is_finished:
        messages.error(
            request,
            "This workflow request has already been completed.",
        )
        return redirect(
            "workflows:request_detail",
            request_id=workflow_request.id,
        )

    if workflow_request.current_step is None:
        messages.error(
            request,
            "This workflow request does not have an active review stage.",
        )
        return redirect(
            "workflows:request_detail",
            request_id=workflow_request.id,
        )

    transition = get_object_or_404(
        WorkflowTransition.objects.select_related(
            "step",
            "target_step",
        ),
        id=transition_id,
    )

    if transition.step_id != workflow_request.current_step_id:
        raise PermissionDenied

    if not can_review_request(
        request.user,
        workflow_request,
    ):
        raise PermissionDenied

    comment = request.POST.get("comment", "").strip()

    try:
        move_request(
            workflow_request=workflow_request,
            transition=transition,
            user=request.user,
            comment=comment,
        )

        messages.success(
            request,
            f"Request {transition.name.lower()} successfully.",
        )

    except ValueError as exc:
        messages.error(request, str(exc))

    return redirect(
        "workflows:request_detail",
        request_id=workflow_request.id,
    )


@login_required
def approval_dashboard(request):
    if not is_manager(request.user):
        raise PermissionDenied

    pending_requests = (
        WorkflowRequest.objects
        .filter(
            status=WorkflowRequest.Status.IN_PROGRESS,
            current_step__assigned_role=request.user.role,
        )
        .select_related(
            "workflow",
            "workflow__application",
            "workflow__application__department",
            "workflow__application__department__school",
            "submitted_by",
            "current_step",
        )
        .order_by("-created_at")
    )

    # Scope the queue after role filtering.
    if request.user.role in [
        request.user.Role.FACULTY,
        request.user.Role.HOD,
    ]:
        if request.user.department_id:
            pending_requests = pending_requests.filter(
                workflow__application__department_id=(
                    request.user.department_id
                ),
            )
        else:
            pending_requests = pending_requests.none()

    elif request.user.role == request.user.Role.HOS:
        if request.user.school_id:
            pending_requests = pending_requests.filter(
                workflow__application__department__school_id=(
                    request.user.school_id
                ),
            )
        else:
            pending_requests = pending_requests.none()

    # ADMIN intentionally remains global.

    return render(
        request,
        "workflows/approval_dashboard.html",
        {
            "pending_requests": pending_requests,
        },
    )


@login_required
def resubmit_request(request, request_id):
    workflow_request = get_object_or_404(
        WorkflowRequest.objects.select_related(
            "workflow",
            "workflow__application",
            "current_step",
            "return_step",
        ).prefetch_related(
            "workflow__application__fields",
            "files",
        ),
        id=request_id,
    )

    if request.user != workflow_request.submitted_by:
        raise PermissionDenied

    if workflow_request.status != WorkflowRequest.Status.CHANGES_REQUESTED:
        messages.error(
            request,
            "This application is not waiting for changes.",
        )
        return redirect(
            "workflows:request_detail",
            request_id=workflow_request.id,
        )

    if workflow_request.return_step is None:
        messages.error(
            request,
            "The original review stage could not be determined.",
        )
        return redirect(
            "workflows:request_detail",
            request_id=workflow_request.id,
        )

    if request.method == "POST":
        application = workflow_request.workflow.application
        fields = application.fields.all()

        form_data = {}

        for field in fields:
            if field.field_type == ApplicationField.FieldType.FILE:
                continue

            if field.field_type == ApplicationField.FieldType.CHECKBOX:
                value = request.POST.get(field.name) == "on"
            else:
                value = request.POST.get(field.name, "").strip()

            if field.is_required and not value:
                messages.error(
                    request,
                    f"{field.label} is required.",
                )
                return redirect(
                    "workflows:request_detail",
                    request_id=workflow_request.id,
                )

            form_data[field.name] = value

        for field in fields:
            if field.field_type != ApplicationField.FieldType.FILE:
                continue

            uploaded_file = request.FILES.get(field.name)

            if field.is_required and not uploaded_file:
                existing_file = workflow_request.files.filter(
                    field_name=field.name
                ).exists()

                if not existing_file:
                    messages.error(
                        request,
                        f"{field.label} is required.",
                    )
                    return redirect(
                        "workflows:request_detail",
                        request_id=workflow_request.id,
                    )

            if uploaded_file:
                workflow_request.files.filter(
                    field_name=field.name
                ).delete()

                WorkflowRequestFile.objects.create(
                    request=workflow_request,
                    field_name=field.name,
                    file=uploaded_file,
                )

        comment = request.POST.get("comment", "").strip()

        previous_step = workflow_request.return_step

        workflow_request.form_data = form_data
        workflow_request.current_step = previous_step
        workflow_request.return_step = None
        workflow_request.status = WorkflowRequest.Status.IN_PROGRESS
        workflow_request.save(
            update_fields=[
                "form_data",
                "current_step",
                "return_step",
                "status",
                "updated_at",
            ]
        )

        WorkflowAction.objects.create(
            request=workflow_request,
            performed_by=request.user,
            action=WorkflowAction.Action.SUBMIT,
            comment=comment,
            from_step=None,
            to_step=previous_step,
        )

        messages.success(
            request,
            "Changes submitted successfully. Your application has been sent back for review.",
        )

        return redirect(
            "workflows:request_detail",
            request_id=workflow_request.id,
        )

    return redirect(
        "workflows:request_detail",
        request_id=workflow_request.id,
    )


# ---------------------------------------------------------------------------
# Application management
# ---------------------------------------------------------------------------

@login_required
def manage_applications(request):
    if not is_manager(request.user):
        raise PermissionDenied

    applications = (
        scoped_applications(request.user)
        .select_related(
            "workflow",
            "department",
            "department__school",
        )
        .prefetch_related(
            "fields",
            "eligibility_rules",
        )
        .order_by("-created_at")
    )

    return render(
        request,
        "workflows/manage_applications.html",
        {
            "applications": applications,
        },
    )


@login_required
def create_application(request):
    if request.user.role not in [
        request.user.Role.FACULTY,
        request.user.Role.HOD,
        request.user.Role.HOS,
        request.user.Role.ADMIN,
    ]:
        raise PermissionDenied

    departments = available_departments(request.user)

    if request.method == "POST":
        name = request.POST.get(
            "name",
            "",
        ).strip()

        description = request.POST.get(
            "description",
            "",
        ).strip()

        category = request.POST.get(
            "category",
            Application.Category.OTHER,
        )

        instructions = request.POST.get(
            "instructions",
            "",
        ).strip()

        requirements = request.POST.get(
            "requirements",
            "",
        ).strip()

        if not name:
            messages.error(
                request,
                "Application name is required.",
            )

            return render(
                request,
                "workflows/create_application.html",
                {
                    "categories": Application.Category.choices,
                    "field_types": ApplicationField.FieldType.choices,
                    "departments": departments,
                },
            )

        if not description:
            messages.error(
                request,
                "Application description is required.",
            )

            return render(
                request,
                "workflows/create_application.html",
                {
                    "categories": Application.Category.choices,
                    "field_types": ApplicationField.FieldType.choices,
                    "departments": departments,
                },
            )

        department_id = resolve_application_department(
            request,
            request.user,
        )

        if department_id is None:
            messages.error(
                request,
                "A department must be selected for this application.",
            )

            return render(
                request,
                "workflows/create_application.html",
                {
                    "categories": Application.Category.choices,
                    "field_types": ApplicationField.FieldType.choices,
                    "departments": departments,
                },
            )

        valid_categories = {
            value
            for value, label in Application.Category.choices
        }

        if category not in valid_categories:
            category = Application.Category.OTHER

        application = Application.objects.create(
            name=name,
            description=description,
            category=category,
            instructions=instructions,
            requirements=requirements,
            department_id=department_id,
            created_by=request.user,
        )

        field_names = request.POST.getlist("field_name")
        field_labels = request.POST.getlist("field_label")
        field_types = request.POST.getlist("field_type")
        field_help_texts = request.POST.getlist(
            "field_help_text"
        )
        field_placeholders = request.POST.getlist(
            "field_placeholder"
        )
        field_required = request.POST.getlist(
            "field_required"
        )
        field_options = request.POST.getlist(
            "field_options"
        )

        valid_field_types = {
            value
            for value, label
            in ApplicationField.FieldType.choices
        }

        for index, field_name in enumerate(field_names):

            field_name = field_name.strip()

            if not field_name:
                continue

            if index >= len(field_labels):
                continue

            if index >= len(field_types):
                continue

            label = field_labels[index].strip()
            field_type = field_types[index]

            if not label:
                continue

            if field_type not in valid_field_types:
                continue

            options = []

            if index < len(field_options):
                raw_options = field_options[index].strip()

                if raw_options:
                    options = [
                        option.strip()
                        for option in raw_options.split(",")
                        if option.strip()
                    ]

            ApplicationField.objects.create(
                application=application,
                name=field_name,
                label=label,
                field_type=field_type,
                help_text=(
                    field_help_texts[index].strip()
                    if index < len(field_help_texts)
                    else ""
                ),
                placeholder=(
                    field_placeholders[index].strip()
                    if index < len(field_placeholders)
                    else ""
                ),
                is_required=str(index) in field_required,
                order=index,
                options=options,
            )

        messages.success(
            request,
            f"Application '{application.name}' created successfully.",
        )

        return redirect(
            "workflows:manage_applications",
        )

    return render(
        request,
        "workflows/create_application.html",
        {
            "categories": Application.Category.choices,
            "field_types": ApplicationField.FieldType.choices,
            "departments": departments,
        },
    )


@login_required
def edit_application(request, application_id):
    application = get_object_or_404(
        scoped_applications(request.user)
        .select_related(
            "department",
            "department__school",
        )
        .prefetch_related("fields"),
        id=application_id,
    )

    if not can_manage_application(
        request.user,
        application,
    ):
        raise PermissionDenied

    departments = available_departments(request.user)

    if request.method == "POST":
        name = request.POST.get(
            "name",
            "",
        ).strip()

        description = request.POST.get(
            "description",
            "",
        ).strip()

        category = request.POST.get(
            "category",
            Application.Category.OTHER,
        )

        instructions = request.POST.get(
            "instructions",
            "",
        ).strip()

        requirements = request.POST.get(
            "requirements",
            "",
        ).strip()

        if not name:
            messages.error(
                request,
                "Application name is required.",
            )

            return render(
                request,
                "workflows/edit_application.html",
                {
                    "application": application,
                    "categories": Application.Category.choices,
                    "fields": application.fields.all(),
                    "field_types": ApplicationField.FieldType.choices,
                    "departments": departments,
                },
            )

        if not description:
            messages.error(
                request,
                "Application description is required.",
            )

            return render(
                request,
                "workflows/edit_application.html",
                {
                    "application": application,
                    "categories": Application.Category.choices,
                    "fields": application.fields.all(),
                    "field_types": ApplicationField.FieldType.choices,
                    "departments": departments,
                },
            )

        department_id = resolve_application_department(
            request,
            request.user,
            current_department_id=application.department_id,
        )

        if department_id is None:
            messages.error(
                request,
                "A department must be selected for this application.",
            )

            return render(
                request,
                "workflows/edit_application.html",
                {
                    "application": application,
                    "categories": Application.Category.choices,
                    "fields": application.fields.all(),
                    "field_types": ApplicationField.FieldType.choices,
                    "departments": departments,
                },
            )

        valid_categories = {
            value
            for value, label in Application.Category.choices
        }

        if category not in valid_categories:
            category = Application.Category.OTHER

        application.name = name
        application.description = description
        application.category = category
        application.instructions = instructions
        application.requirements = requirements
        application.department_id = department_id

        application.save()

        application.fields.all().delete()

        field_names = request.POST.getlist("field_name")
        field_labels = request.POST.getlist("field_label")
        field_types = request.POST.getlist("field_type")
        field_help_texts = request.POST.getlist(
            "field_help_text"
        )
        field_placeholders = request.POST.getlist(
            "field_placeholder"
        )
        field_required = request.POST.getlist(
            "field_required"
        )
        field_options = request.POST.getlist(
            "field_options"
        )

        valid_field_types = {
            value
            for value, label
            in ApplicationField.FieldType.choices
        }

        for index, field_name in enumerate(field_names):

            field_name = field_name.strip()

            if not field_name:
                continue

            if index >= len(field_labels):
                continue

            if index >= len(field_types):
                continue

            label = field_labels[index].strip()
            field_type = field_types[index]

            if not label:
                continue

            if field_type not in valid_field_types:
                continue

            options = []

            if index < len(field_options):
                raw_options = field_options[index].strip()

                if raw_options:
                    options = [
                        option.strip()
                        for option in raw_options.split(",")
                        if option.strip()
                    ]

            ApplicationField.objects.create(
                application=application,
                name=field_name,
                label=label,
                field_type=field_type,
                help_text=(
                    field_help_texts[index].strip()
                    if index < len(field_help_texts)
                    else ""
                ),
                placeholder=(
                    field_placeholders[index].strip()
                    if index < len(field_placeholders)
                    else ""
                ),
                is_required=str(index) in field_required,
                order=index,
                options=options,
            )

        messages.success(
            request,
            f"Application '{application.name}' updated successfully.",
        )

        return redirect(
            "workflows:manage_applications",
        )

    return render(
        request,
        "workflows/edit_application.html",
        {
            "application": application,
            "categories": Application.Category.choices,
            "fields": application.fields.all(),
            "field_types": ApplicationField.FieldType.choices,
            "departments": departments,
        },
    )


@login_required
def toggle_application(request, application_id):
    application = get_object_or_404(
        scoped_applications(request.user),
        id=application_id,
    )

    if not can_manage_application(
        request.user,
        application,
    ):
        raise PermissionDenied

    if request.method != "POST":
        return redirect(
            "workflows:manage_applications",
        )

    application.is_active = not application.is_active

    application.save(
        update_fields=[
            "is_active",
            "updated_at",
        ]
    )

    status = (
        "activated"
        if application.is_active
        else "deactivated"
    )

    messages.success(
        request,
        f"Application '{application.name}' has been {status}.",
    )

    return redirect(
        "workflows:manage_applications",
    )

# ---------------------------------------------------------------------------
# Approval policy / generated workflow
# ---------------------------------------------------------------------------

@login_required
def configure_approval_policy(request, application_id):
    application = get_object_or_404(
        scoped_applications(request.user),
        id=application_id,
    )

    if not can_manage_application(request.user, application):
        raise PermissionDenied

    policy, _ = ApprovalPolicy.objects.get_or_create(
        application=application
    )

    if request.method == "POST":
        policy.faculty_review = (
            request.POST.get("faculty_review") == "on"
        )
        policy.hod_review = (
            request.POST.get("hod_review") == "on"
        )
        policy.hos_review = (
            request.POST.get("hos_review") == "on"
        )
        policy.admin_review = (
            request.POST.get("admin_review") == "on"
        )
        policy.allow_changes_requested = (
            request.POST.get("allow_changes_requested") == "on"
        )
        policy.allow_rejection = (
            request.POST.get("allow_rejection") == "on"
        )

        try:
            policy.save()

            generate_workflow(
                application=application,
                user=request.user,
            )

            messages.success(
                request,
                "Approval policy and workflow updated successfully.",
            )

            return redirect(
                "workflows:manage_applications"
            )

        except ValueError as exc:
            messages.error(request, str(exc))

    return render(
        request,
        "workflows/approval_policy.html",
        {
            "application": application,
            "policy": policy,
        },
    )


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------

def get_eligibility_options(
    user,
):
    departments = available_departments(user)

    users = User.objects.filter(
        is_active=True,
    )

    programs = (
        users
        .exclude(
            program__isnull=True,
        )
        .exclude(
            program="",
        )
        .values_list(
            "program",
            flat=True,
        )
        .distinct()
        .order_by(
            "program",
        )
    )

    years = (
        users
        .exclude(
            year__isnull=True,
        )
        .values_list(
            "year",
            flat=True,
        )
        .distinct()
        .order_by(
            "year",
        )
    )

    semesters = (
        users
        .exclude(
            semester__isnull=True,
        )
        .values_list(
            "semester",
            flat=True,
        )
        .distinct()
        .order_by(
            "semester",
        )
    )

    batches = (
        users
        .exclude(
            batch__isnull=True,
        )
        .values_list(
            "batch",
            flat=True,
        )
        .distinct()
        .order_by(
            "batch",
        )
    )

    return {
        "roles": User.Role.choices,
        "departments": departments,
        "programs": programs,
        "years": years,
        "semesters": semesters,
        "batches": batches,
    }


def get_rule_values(
    request,
    field,
    operator,
    user,
):
    options = get_eligibility_options(
        user,
    )

    is_multiple = operator in [
        ApplicationEligibilityRule.Operator.IN,
        ApplicationEligibilityRule.Operator.NOT_IN,
    ]

    field_names = {
        ApplicationEligibilityRule.Field.ROLE:
            "role_value",

        ApplicationEligibilityRule.Field.DEPARTMENT:
            "department_value",

        ApplicationEligibilityRule.Field.PROGRAM:
            "program_value",

        ApplicationEligibilityRule.Field.YEAR:
            "year_value",

        ApplicationEligibilityRule.Field.SEMESTER:
            "semester_value",

        ApplicationEligibilityRule.Field.BATCH:
            "batch_value",
    }

    field_name = field_names.get(
        field,
    )

    if not field_name:
        return None, "Invalid eligibility field."

    if is_multiple:

        values = request.POST.getlist(
            field_name,
        )

    else:

        value = request.POST.get(
            field_name,
            "",
        ).strip()

        values = [value] if value else []

    values = [
        str(value).strip()
        for value in values
        if str(value).strip()
    ]

    values = list(
        dict.fromkeys(values)
    )

    if not values:
        return None, (
            "Please select at least one value."
        )

    # ROLE

    if field == ApplicationEligibilityRule.Field.ROLE:

        valid_values = {
            value
            for value, label
            in options["roles"]
        }

        if any(
            value not in valid_values
            for value in values
        ):
            return None, (
                "Please select valid roles."
            )

    # DEPARTMENT

    elif field == (
        ApplicationEligibilityRule.Field.DEPARTMENT
    ):

        valid_values = {
            str(department.id)
            for department
            in options["departments"]
        }

        if any(
            value not in valid_values
            for value in values
        ):
            return None, (
                "Please select valid departments."
            )

    # PROGRAM

    elif field == (
        ApplicationEligibilityRule.Field.PROGRAM
    ):

        valid_values = {
            str(program)
            for program
            in options["programs"]
        }

        if any(
            value not in valid_values
            for value in values
        ):
            return None, (
                "Please select valid programs."
            )

    # YEAR

    elif field == (
        ApplicationEligibilityRule.Field.YEAR
    ):

        valid_values = {
            str(year)
            for year
            in options["years"]
        }

        if any(
            value not in valid_values
            for value in values
        ):
            return None, (
                "Please select valid years."
            )

    # SEMESTER

    elif field == (
        ApplicationEligibilityRule.Field.SEMESTER
    ):

        valid_values = {
            str(semester)
            for semester
            in options["semesters"]
        }

        if any(
            value not in valid_values
            for value in values
        ):
            return None, (
                "Please select valid semesters."
            )

    # BATCH

    elif field == (
        ApplicationEligibilityRule.Field.BATCH
    ):

        valid_values = {
            str(batch)
            for batch
            in options["batches"]
        }

        if any(
            value not in valid_values
            for value in values
        ):
            return None, (
                "Please select valid batches."
            )

    return ",".join(values), None


def get_eligibility_context(
    user,
):
    options = get_eligibility_options(
        user,
    )

    return {
        "eligibility_fields": (
            ApplicationEligibilityRule.Field.choices
        ),
        "operators": (
            ApplicationEligibilityRule.Operator.choices
        ),
        "roles": options["roles"],
        "departments": options["departments"],
        "programs": options["programs"],
        "years": options["years"],
        "semesters": options["semesters"],
        "batches": options["batches"],
    }


@login_required
def manage_eligibility_rules(
    request,
    application_id,
):
    application = get_object_or_404(
        scoped_applications(
            request.user
        ),
        pk=application_id,
    )

    if not can_manage_application(
        request.user,
        application,
    ):
        return HttpResponseForbidden(
            "You do not have permission "
            "to manage this application."
        )

    rules = (
        application
        .eligibility_rules
        .all()
    )

    if request.method == "POST":

        field = request.POST.get(
            "field",
            "",
        ).strip()

        operator = request.POST.get(
            "operator",
            "",
        ).strip()

        valid_fields = {
            value
            for value, label
            in ApplicationEligibilityRule.Field.choices
        }

        valid_operators = {
            value
            for value, label
            in ApplicationEligibilityRule.Operator.choices
        }

        if field not in valid_fields:

            messages.error(
                request,
                "Invalid eligibility field.",
            )

            return redirect(
                "workflows:manage_eligibility_rules",
                application_id=application.id,
            )

        if operator not in valid_operators:

            messages.error(
                request,
                "Invalid eligibility operator.",
            )

            return redirect(
                "workflows:manage_eligibility_rules",
                application_id=application.id,
            )

        value, error = get_rule_values(
            request,
            field,
            operator,
            request.user,
        )

        if error:

            messages.error(
                request,
                error,
            )

            return redirect(
                "workflows:manage_eligibility_rules",
                application_id=application.id,
            )

        ApplicationEligibilityRule.objects.create(
            application=application,
            field=field,
            operator=operator,
            value=value,
        )

        messages.success(
            request,
            "Eligibility rule added successfully.",
        )

        return redirect(
            "workflows:manage_eligibility_rules",
            application_id=application.id,
        )

    context = get_eligibility_context(
        request.user,
    )

    context.update(
        {
            "application": application,
            "rules": rules,
        }
    )

    return render(
        request,
        "workflows/manage_eligibility_rules.html",
        context,
    )


@login_required
def delete_eligibility_rule(
    request,
    application_id,
    rule_id,
):
    application = get_object_or_404(
        scoped_applications(
            request.user
        ),
        pk=application_id,
    )

    if not can_manage_application(
        request.user,
        application,
    ):
        return HttpResponseForbidden(
            "You do not have permission "
            "to manage this application."
        )

    rule = get_object_or_404(
        ApplicationEligibilityRule,
        pk=rule_id,
        application=application,
    )

    if request.method != "POST":

        return HttpResponseForbidden(
            "Invalid request method."
        )

    rule.delete()

    messages.success(
        request,
        "Eligibility rule removed successfully.",
    )

    return redirect(
        "workflows:manage_eligibility_rules",
        application_id=application.id,
    )


@login_required
def edit_eligibility_rule(
    request,
    application_id,
    rule_id,
):
    application = get_object_or_404(
        scoped_applications(
            request.user
        ),
        pk=application_id,
    )

    if not can_manage_application(
        request.user,
        application,
    ):
        return HttpResponseForbidden(
            "You do not have permission "
            "to manage this application."
        )

    rule = get_object_or_404(
        ApplicationEligibilityRule,
        pk=rule_id,
        application=application,
    )

    if request.method == "POST":

        field = request.POST.get(
            "field",
            "",
        ).strip()

        operator = request.POST.get(
            "operator",
            "",
        ).strip()

        valid_fields = {
            value
            for value, label
            in ApplicationEligibilityRule.Field.choices
        }

        valid_operators = {
            value
            for value, label
            in ApplicationEligibilityRule.Operator.choices
        }

        if field not in valid_fields:

            messages.error(
                request,
                "Invalid eligibility field.",
            )

            return redirect(
                "workflows:edit_eligibility_rule",
                application_id=application.id,
                rule_id=rule.id,
            )

        if operator not in valid_operators:

            messages.error(
                request,
                "Invalid eligibility operator.",
            )

            return redirect(
                "workflows:edit_eligibility_rule",
                application_id=application.id,
                rule_id=rule.id,
            )

        value, error = get_rule_values(
            request,
            field,
            operator,
            request.user,
        )

        if error:

            messages.error(
                request,
                error,
            )

            return redirect(
                "workflows:edit_eligibility_rule",
                application_id=application.id,
                rule_id=rule.id,
            )

        rule.field = field
        rule.operator = operator
        rule.value = value

        rule.save()

        messages.success(
            request,
            "Eligibility rule updated successfully.",
        )

        return redirect(
            "workflows:manage_eligibility_rules",
            application_id=application.id,
        )

    context = get_eligibility_context(
        request.user,
    )

    context.update(
        {
            "application": application,
            "rule": rule,
        }
    )

    return render(
        request,
        "workflows/edit_eligibility_rule.html",
        context,
    )