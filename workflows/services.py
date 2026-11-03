from django.db import transaction

from .models import (
    ApprovalPolicy,
    Workflow,
    WorkflowStep,
    WorkflowTransition,
)


ROLE_CONFIG = {
    "FACULTY": {
        "name": "Faculty Review",
        "description": "Application review by faculty.",
        "approve": "Verify Application",
    },
    "HOD": {
        "name": "HOD Review",
        "description": "Application review by the Head of Department.",
        "approve": "Approve Application",
    },
    "HOS": {
        "name": "HOS Review",
        "description": "Application review by the Head of School.",
        "approve": "Grant Final Approval",
    },
    "ADMIN": {
        "name": "Administrative Review",
        "description": "Application review by an administrator.",
        "approve": "Approve Application",
    },
}


@transaction.atomic
def generate_workflow(application, user):
    policy = ApprovalPolicy.objects.filter(
        application=application
    ).first()

    if policy is None:
        raise ValueError(
            "This application does not have an approval policy."
        )

    selected_roles = []

    if policy.faculty_review:
        selected_roles.append("FACULTY")

    if policy.hod_review:
        selected_roles.append("HOD")

    if policy.hos_review:
        selected_roles.append("HOS")

    if policy.admin_review:
        selected_roles.append("ADMIN")

    if not selected_roles:
        raise ValueError(
            "At least one review level must be selected."
        )

    workflow = Workflow.objects.filter(
        application=application
    ).first()

    if workflow and workflow.requests.exists():
        raise ValueError(
            "This application already has submitted requests. "
            "The approval policy cannot be regenerated."
        )

    if workflow is None:
        workflow = Workflow.objects.create(
            application=application,
            name=f"{application.name} Approval Workflow",
            description=(
                "Automatically generated approval workflow "
                "for this application."
            ),
            created_by=user,
            is_active=True,
        )
    else:
        workflow.name = f"{application.name} Approval Workflow"
        workflow.description = (
            "Automatically generated approval workflow "
            "for this application."
        )
        workflow.created_by = user
        workflow.is_active = True
        workflow.save()

    WorkflowStep.objects.filter(
        workflow=workflow
    ).delete()

    steps = []

    for order, role in enumerate(selected_roles, start=1):
        config = ROLE_CONFIG[role]

        step = WorkflowStep.objects.create(
            workflow=workflow,
            name=config["name"],
            description=config["description"],
            assigned_role=role,
            order=order,
        )

        steps.append(step)

    for index, step in enumerate(steps):
        next_step = (
            steps[index + 1]
            if index + 1 < len(steps)
            else None
        )

        config = ROLE_CONFIG[step.assigned_role]

        WorkflowTransition.objects.create(
            step=step,
            name=config["approve"],
            action=WorkflowTransition.Action.APPROVE,
            target_step=next_step,
        )

        if policy.allow_changes_requested:
            WorkflowTransition.objects.create(
                step=step,
                name="Request Changes",
                action=WorkflowTransition.Action.REQUEST_CHANGES,
                target_step=None,
            )

        if policy.allow_rejection:
            WorkflowTransition.objects.create(
                step=step,
                name="Reject Application",
                action=WorkflowTransition.Action.REJECT,
                target_step=None,
            )

    return workflow

