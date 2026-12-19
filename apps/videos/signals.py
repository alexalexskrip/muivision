"""Удаление файлов видео с диска вместе с записью в БД."""

import shutil
from pathlib import Path

from django.conf import settings
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import UploadSession, Video


@receiver(post_delete, sender=Video)
def delete_video_files(sender, instance: Video, **kwargs):
    for field in (instance.file, instance.signer_file, instance.thumbnail):
        if field:
            field.storage.delete(field.name)
    if instance.hls_path:
        hls_dir = (Path(settings.MEDIA_ROOT) / instance.hls_path).parent
        media_root = Path(settings.MEDIA_ROOT).resolve()
        if hls_dir.resolve().is_relative_to(media_root) and hls_dir.resolve() != media_root:
            shutil.rmtree(hls_dir, ignore_errors=True)


@receiver(post_delete, sender=UploadSession)
def delete_upload_tmp(sender, instance: UploadSession, **kwargs):
    instance.tmp_path.unlink(missing_ok=True)
