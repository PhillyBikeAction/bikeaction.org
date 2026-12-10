from csvexport.actions import csvexport
from django.contrib import admin

from finance.models import Reimbursement, ReimbursementSupportingMaterial


@admin.action(description="Mark selected reimbursements as payment completed")
def mark_completed(modeladmin, request, queryset):
    queryset.update(completed=True)


class ReimbursementSupportingMaterialInline(admin.TabularInline):
    model = ReimbursementSupportingMaterial
    extra = 0
    fields = ("file", "uploaded_at")
    readonly_fields = ("file", "uploaded_at")

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReimbursementAdmin(admin.ModelAdmin):
    inlines = (ReimbursementSupportingMaterialInline,)
    actions = [csvexport, mark_completed]
    list_display = [
        "get_name",
        "vendor_name",
        "amount",
        "expense_date",
        "reimbursement_method",
        "completed",
    ]
    list_filter = ["completed", "reimbursement_method", "expense_date"]
    list_select_related = ["profile__user"]
    search_fields = [
        "profile__user__first_name",
        "profile__user__last_name",
        "profile__user__email",
        "vendor_name",
    ]
    ordering = ["-created_at"]
    readonly_fields = [
        "created_at",
        "updated_at",
        "profile",
        "vendor_name",
        "amount",
        "expense_date",
        "explanation",
        "reimbursement_method",
        "payment_contact",
    ]

    csvexport_selected_fields = [
        "created_at",
        "profile.user.first_name",
        "profile.user.last_name",
        "profile.user.email",
        "vendor_name",
        "amount",
        "expense_date",
        "explanation",
        "get_reimbursement_method_display",
        "payment_contact",
        "completed",
    ]

    def get_name(self, obj):
        return f"{obj.profile.user.first_name} {obj.profile.user.last_name}"


admin.site.register(Reimbursement, ReimbursementAdmin)
