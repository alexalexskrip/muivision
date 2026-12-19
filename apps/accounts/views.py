from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.urls import reverse_lazy
from django.views.generic import CreateView, UpdateView

from .forms import LoginForm, ProfileForm, RegistrationForm
from .models import AuditLog, Notification


class RegisterView(CreateView):
    form_class = RegistrationForm
    template_name = 'accounts/register.html'
    success_url = reverse_lazy('home')

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect('home')
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        AuditLog.log(self.object, 'register', self.object, self.request)
        login(self.request, self.object, backend='django.contrib.auth.backends.ModelBackend')
        messages.success(self.request, f'Добро пожаловать, {self.object.first_name}! Регистрация завершена.')
        return response


class LoginView(auth_views.LoginView):
    form_class = LoginForm
    template_name = 'accounts/login.html'
    redirect_authenticated_user = True


class LogoutView(auth_views.LogoutView):
    pass


class ProfileView(LoginRequiredMixin, UpdateView):
    form_class = ProfileForm
    template_name = 'accounts/profile.html'
    success_url = reverse_lazy('profile')

    def get_object(self, queryset=None):
        return self.request.user

    def form_valid(self, form):
        messages.success(self.request, 'Настройки сохранены.')
        AuditLog.log(self.request.user, 'profile_update', self.request.user, self.request,
                     fields=form.changed_data)
        return super().form_valid(form)


@receiver(user_logged_in)
def _log_login(sender, request, user, **kwargs):
    AuditLog.log(user, 'login', user, request)


@receiver(user_logged_out)
def _log_logout(sender, request, user, **kwargs):
    if user is not None:
        AuditLog.log(user, 'logout', user, request)


# ---------- Уведомления ----------

@login_required
def notifications(request):
    qs = Notification.objects.filter(user=request.user)
    page = Paginator(qs, 30).get_page(request.GET.get('page'))
    unread_ids = [n.pk for n in page.object_list if not n.is_read]
    response = render(request, 'accounts/notifications.html', {'page_obj': page, 'unread_ids': unread_ids})
    # открыть список = прочитать показанные уведомления
    Notification.objects.filter(pk__in=unread_ids).update(is_read=True)
    return response


@login_required
def notification_go(request, pk):
    """Переход по уведомлению с отметкой «прочитано»."""
    note = get_object_or_404(Notification, pk=pk, user=request.user)
    if not note.is_read:
        note.is_read = True
        note.save(update_fields=['is_read'])
    url = note.url if url_has_allowed_host_and_scheme(note.url, allowed_hosts={request.get_host()}) else ''
    return redirect(url or 'notifications')


@login_required
@require_POST
def notifications_read_all(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return redirect('notifications')