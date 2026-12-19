from django.apps import AppConfig
from django.db.models.signals import post_migrate


class AccountsConfig(AppConfig):
    name = 'apps.accounts'
    verbose_name = 'Пользователи'

    def ready(self):
        from .permissions import ensure_groups
        # Без sender: права приложений videos/ai создаются позже accounts,
        # поэтому группа обновляется после migrate каждого приложения.
        post_migrate.connect(ensure_groups, dispatch_uid='accounts_ensure_groups')
