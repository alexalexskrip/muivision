from django.contrib import admin

from .models import (Bookmark, ModerationReview, Playlist, PlaylistItem, ProcessingJob,
                     Progress, Subscription, UploadSession, Video)


class ProcessingJobInline(admin.TabularInline):
    model = ProcessingJob
    extra = 0
    readonly_fields = ('kind', 'status', 'started_at', 'finished_at', 'error')
    can_delete = False


class ModerationReviewInline(admin.TabularInline):
    model = ModerationReview
    extra = 0


@admin.register(Video)
class VideoAdmin(admin.ModelAdmin):
    list_display = ('title', 'uploaded_by', 'lesson', 'status', 'moderation_status',
                    'is_published', 'views_count', 'created_at')
    list_filter = ('status', 'moderation_status', 'is_published', 'ai_mode', 'video_type', 'category')
    search_fields = ('title', 'description')
    readonly_fields = ('uid', 'duration_seconds', 'hls_path', 'views_count', 'created_at', 'updated_at')
    filter_horizontal = ('tags',)
    inlines = [ProcessingJobInline, ModerationReviewInline]
    fieldsets = (
        (None, {'fields': ('uid', 'title', 'description', 'lesson', 'category', 'tags', 'uploaded_by')}),
        ('Файлы', {'fields': ('file', 'signer_file', 'video_type', 'thumbnail', 'duration_seconds', 'hls_path')}),
        ('Обработка и публикация', {'fields': ('status', 'processing_error', 'ai_mode', 'moderation_status',
                                               'is_published', 'published_at', 'views_count')}),
        ('Даты', {'fields': ('created_at', 'updated_at')}),
    )


@admin.register(UploadSession)
class UploadSessionAdmin(admin.ModelAdmin):
    list_display = ('filename', 'user', 'received', 'size', 'updated_at')
    readonly_fields = ('id', 'user', 'filename', 'size', 'received', 'fingerprint', 'created_at', 'updated_at')


@admin.register(ProcessingJob)
class ProcessingJobAdmin(admin.ModelAdmin):
    list_display = ('video', 'kind', 'status', 'started_at', 'finished_at')
    list_filter = ('kind', 'status')


@admin.register(Progress)
class ProgressAdmin(admin.ModelAdmin):
    list_display = ('user', 'video', 'status', 'current_position_seconds', 'last_watched_at')
    list_filter = ('status',)


@admin.register(Bookmark)
class BookmarkAdmin(admin.ModelAdmin):
    list_display = ('user', 'video', 'position_seconds', 'note')


class PlaylistItemInline(admin.TabularInline):
    model = PlaylistItem
    extra = 1


@admin.register(Playlist)
class PlaylistAdmin(admin.ModelAdmin):
    list_display = ('title', 'owner', 'is_public', 'created_at')
    inlines = [PlaylistItemInline]


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ('user', 'course', 'created_at')


@admin.register(ModerationReview)
class ModerationReviewAdmin(admin.ModelAdmin):
    list_display = ('video', 'moderator', 'decision', 'created_at')
    list_filter = ('decision',)
