"""Ролевая модель доступа (RBAC).

| Роль          | Сайт                                   | Админка                                |
|---------------|----------------------------------------|----------------------------------------|
| гость         | просмотр опубликованных открытых видео | —                                      |
| студент       | + история, закладки, плейлисты, подписки | —                                    |
| преподаватель | + загрузка и управление своими видео   | —                                      |
| модератор     | + очередь модерации, правка глоссов    | видео, субтитры, сурдоперевод, жесты   |
| администратор | всё                                    | всё (суперпользователь)                |
"""

from functools import wraps

from django.contrib.auth.mixins import AccessMixin
from django.core.exceptions import PermissionDenied

from .models import User

TEACHER_ROLES = (User.Role.TEACHER, User.Role.ADMIN)
MODERATOR_ROLES = (User.Role.MODERATOR, User.Role.ADMIN)

# Права группы «Модераторы» в админке: (app_label, codename)
MODERATOR_PERMISSIONS = [
    ('videos', 'view_video'), ('videos', 'change_video'),
    ('videos', 'view_moderationreview'), ('videos', 'add_moderationreview'),
    ('videos', 'view_processingjob'),
    ('ai', 'view_subtitle'), ('ai', 'change_subtitle'),
    ('ai', 'view_signtrack'), ('ai', 'change_signtrack'),
    ('ai', 'view_gesture'), ('ai', 'add_gesture'), ('ai', 'change_gesture'),
    ('catalog', 'view_category'), ('catalog', 'view_tag'), ('catalog', 'add_tag'),
]
MODERATORS_GROUP = 'Модераторы'


def has_role(user, roles) -> bool:
    return bool(user.is_authenticated and (user.is_superuser or user.role in roles))


class RoleRequiredMixin(AccessMixin):
    """Для class-based views: `allowed_roles = TEACHER_ROLES`.

    Гость перенаправляется на вход, пользователь без нужной роли получает 403.
    """

    allowed_roles: tuple = ()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not has_role(request.user, self.allowed_roles):
            raise PermissionDenied('Недостаточно прав для этого раздела.')
        return super().dispatch(request, *args, **kwargs)


class TeacherRequiredMixin(RoleRequiredMixin):
    allowed_roles = TEACHER_ROLES


class ModeratorRequiredMixin(RoleRequiredMixin):
    allowed_roles = MODERATOR_ROLES


def role_required(*roles):
    """Для функций-представлений: `@role_required('teacher', 'admin')`."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login
                return redirect_to_login(request.get_full_path())
            if not has_role(request.user, roles):
                raise PermissionDenied('Недостаточно прав для этого раздела.')
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def ensure_groups(**kwargs):
    """Создаёт группу «Модераторы» с правами (вызывается после migrate)."""
    from django.contrib.auth.models import Group, Permission

    group, _ = Group.objects.get_or_create(name=MODERATORS_GROUP)
    perms = [
        p for app, code in MODERATOR_PERMISSIONS
        for p in Permission.objects.filter(content_type__app_label=app, codename=code)
    ]
    group.permissions.set(perms)
