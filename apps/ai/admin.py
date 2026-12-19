from django.contrib import admin

from .models import Gesture, SignTrack, Subtitle


@admin.register(Subtitle)
class SubtitleAdmin(admin.ModelAdmin):
    list_display = ('video', 'language', 'source', 'model_version', 'confidence', 'updated_at')
    list_filter = ('language', 'source')
    search_fields = ('video__title', 'transcript')


@admin.register(SignTrack)
class SignTrackAdmin(admin.ModelAdmin):
    list_display = ('video', 'title', 'language', 'status', 'is_default', 'edited_manually', 'updated_at')
    list_filter = ('status', 'language', 'edited_manually')
    search_fields = ('video__title',)


@admin.register(Gesture)
class GestureAdmin(admin.ModelAdmin):
    list_display = ('gloss', 'lemma', 'duration_ms', 'verified')
    list_filter = ('verified',)
    search_fields = ('gloss', 'lemma', 'synonyms')
