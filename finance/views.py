from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.urls import reverse
from django.views.generic import CreateView
from django.http import HttpResponseRedirect

from finance.forms import MAX_EXPENSE_SUPPORT_FILES, ReimbursementForm
from finance.models import Reimbursement, ReimbursementSupportingMaterial


class ReimbursementCreateView(LoginRequiredMixin, CreateView):
    model = Reimbursement
    form_class = ReimbursementForm
    template_name = "reimbursement.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["max_expense_support_files"] = MAX_EXPENSE_SUPPORT_FILES
        return context

    def form_valid(self, form):
        user = self.request.user
        form.instance.first_name = user.first_name
        form.instance.last_name = user.last_name
        form.instance.email = user.email
        with transaction.atomic():
            reimbursement = form.save()
            ReimbursementSupportingMaterial.objects.bulk_create(
                ReimbursementSupportingMaterial(application=reimbursement, file=file)
                for file in form.cleaned_data["expense_support"]
            )
        messages.add_message(
            self.request,
            messages.INFO,
            "Reimbursement request submitted!",
        )
        return HttpResponseRedirect(reverse("profile"))
