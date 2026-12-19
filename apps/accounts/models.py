from django.contrib.auth.models import AbstractUser, UserManager as BaseUserManager
from django.db import models


class UserManager(BaseUserManager):
    def create_superuser(self, username=None, email=None, password=None, **extra_fields):
        extra_fields.setdefault('role', 'admin')
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    """Пользователь системы (таблица users).

    Вход по университетской почте. Роли
    (гость = неавторизованный пользователь, отдельной роли не требует).
    """

    class Role(models.TextChoices):
        STUDENT = 'student', 'Студент'
        TEACHER = 'teacher', 'Преподаватель'
        MODERATOR = 'moderator', 'Модератор'
        ADMIN = 'admin', 'Администратор'

    email = models.EmailField('университетская почта', unique=True)
    role = models.CharField('роль', max_length=16, choices=Role.choices, default=Role.STUDENT)
    patronymic = models.CharField('отчество', max_length=100, blank=True)
    student_id = models.CharField('студенческий / табельный номер', max_length=32, blank=True)
    institute = models.ForeignKey(
        'catalog.Institute', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='users', verbose_name='институт',
    )
    # Настройки доступности
    font_scale = models.PositiveSmallIntegerField('масштаб шрифта, %', default=100)
    high_contrast = models.BooleanField('высокая контрастность', default=False)
    sign_by_default = models.BooleanField('включать сурдоперевод автоматически', default=True)
    subtitles_by_default = models.BooleanField('включать субтитры автоматически', default=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['username', 'first_name', 'last_name']

    class Meta:
        db_table = 'users'
        verbose_name = 'пользователь'
        verbose_name_plural = 'пользователи'

    def __str__(self):
        full = ' '.join(p for p in (self.last_name, self.first_name, self.patronymic) if p)
        return full or self.email

    def save(self, *args, **kwargs):
        # Права в админке следуют из роли: администратор — суперпользователь,
        # модератор — сотрудник с правами группы «Модераторы», остальные — без доступа.
        self.is_superuser = self.role == self.Role.ADMIN
        self.is_staff = self.role in (self.Role.MODERATOR, self.Role.ADMIN)
        super().save(*args, **kwargs)
        self._sync_moderator_group()

    def _sync_moderator_group(self):
        from django.contrib.auth.models import Group

        from .permissions import MODERATORS_GROUP

        group = Group.objects.filter(name=MODERATORS_GROUP).first()
        if group is None:
            return
        if self.role == self.Role.MODERATOR:
            self.groups.add(group)
        else:
            self.groups.remove(group)

    @property
    def is_teacher(self):
        return self.role in (self.Role.TEACHER, self.Role.ADMIN)

    @property
    def is_moderator(self):
        return self.role in (self.Role.MODERATOR, self.Role.ADMIN)


class AuditLog(models.Model):
    """Журнал действий пользователей."""

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='audit_entries', verbose_name='пользователь')
    action = models.CharField('действие', max_length=64)
    object_type = models.CharField('тип объекта', max_length=64, blank=True)
    object_id = models.CharField('ID объекта', max_length=64, blank=True)
    details = models.JSONField('подробности', default=dict, blank=True)
    ip_address = models.GenericIPAddressField('IP-адрес', null=True, blank=True)
    created_at = models.DateTimeField('время', auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'audit_log'
        ordering = ['-created_at']
        verbose_name = 'запись журнала'
        verbose_name_plural = 'журнал действий'

    def __str__(self):
        return f'{self.created_at:%d.%m.%Y %H:%M} {self.user}: {self.action}'

    @classmethod
    def log(cls, user, action, obj=None, request=None, **details):
        return cls.objects.create(
            user=user if getattr(user, 'is_authenticated', False) else None,
            action=action,
            object_type=obj._meta.label if obj is not None else '',
            object_id=str(obj.pk) if obj is not None else '',
            details=details,
            ip_address=request.META.get('REMOTE_ADDR') if request else None,
        )


class Notification(models.Model):
    """Уведомление на сайте (решения модератора, повторная отправка на проверку) — колокольчик в шапке."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications', verbose_name='получатель')
    text = models.CharField('текст', max_length=255)
    url = models.CharField('ссылка', max_length=255, blank=True)
    kind = models.CharField('тип', max_length=32, blank=True)
    is_read = models.BooleanField('прочитано', default=False)
    created_at = models.DateTimeField('создано', auto_now_add=True)

    class Meta:
        db_table = 'notifications'
        ordering = ['-created_at']
        verbose_name = 'уведомление'
        verbose_name_plural = 'уведомления'
        indexes = [models.Index(fields=['user', 'is_read'], name='idx_notifications_unread')]

    def __str__(self):
        return f'{self.user}: {self.text}'

    @classmethod
    def send(cls, users, text, url='', kind=''):
        """Одному пользователю или нескольким; повтор того же непрочитанного уведомления не создаётся."""
        if isinstance(users, User):
            users = [users]
        created = []
        for user in users:
            if not cls.objects.filter(user=user, text=text, url=url, is_read=False).exists():
                created.append(cls(user=user, text=text[:255], url=url, kind=kind))
        return cls.objects.bulk_create(created)