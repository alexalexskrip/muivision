from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import AuditLog, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('email', 'last_name', 'first_name', 'role', 'institute', 'is_active')
    list_filter = ('role', 'institute', 'is_active', 'is_staff')
    search_fields = ('email', 'last_name', 'first_name', 'student_id')
    ordering = ('email',)
    # is_staff / is_superuser / группы выставляются автоматически по роли (User.save)
    fieldsets = (
        (None, {'fields': ('email', 'username', 'password')}),
        ('Личные данные', {'fields': ('last_name', 'first_name', 'patronymic')}),
        ('Университет', {'fields': ('role', 'student_id', 'institute', 'is_active')}),
        ('Доступность', {'fields': ('font_scale', 'high_contrast', 'sign_by_default', 'subtitles_by_default')}),
        ('Служебное', {'fields': ('is_staff', 'is_superuser', 'groups', 'last_login', 'date_joined')}),
    )
    readonly_fields = ('is_staff', 'is_superuser', 'groups', 'last_login', 'date_joined')
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'username', 'first_name', 'last_name', 'role', 'institute',
                       'password1', 'password2'),
        }),
    )


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'action', 'object_type', 'object_id', 'ip_address')
    list_filter = ('action', 'object_type')
    search_fields = ('user__email', 'action', 'object_id')
    date_hierarchy = 'created_at'

    # Журнал только для чтения: записи нельзя править или удалять из админки
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
