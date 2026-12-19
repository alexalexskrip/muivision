"""Студия: проверка и исправление субтитров человеком (режим «с проверкой человеком»)."""

from django import forms
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import AuditLog
from apps.ai import vtt
from apps.ai.models import Subtitle

from .models import ProcessingJob, Video
from .processing import pipeline
from .studio_views import ACTIVE, editor_required, get_editable_video

LANGUAGES = [('ru', 'Русский'), ('en', 'Английский')]
LOW_CONFIDENCE = 0.6  # реплики ниже порога подсвечиваются: их стоит проверить
MAX_FILE = 2 * 1024 * 1024


class SubtitleUploadForm(forms.Form):
    language = forms.ChoiceField(label='Язык', choices=LANGUAGES)
    file = forms.FileField(label='Файл WebVTT или SRT', help_text='.vtt или .srt, до 2 МБ, UTF-8')

    def clean_file(self):
        f = self.cleaned_data['file']
        if not f.name.lower().endswith(('.vtt', '.srt')):
            raise forms.ValidationError('Нужен файл .vtt или .srt.')
        if f.size > MAX_FILE:
            raise forms.ValidationError('Файл больше 2 МБ.')
        try:
            text = f.read().decode('utf-8-sig')
        except UnicodeDecodeError:
            raise forms.ValidationError('Файл должен быть в кодировке UTF-8.') from None
        try:
            self.segments = vtt.parse(text)
        except vtt.SubtitleFormatError as exc:
            raise forms.ValidationError(str(exc)) from None
        return f


def _keep_asr_details(new_segments, old_segments):
    """Неизменённые реплики сохраняют уверенность и пословные таймкоды распознавания (нужны глоссам)."""
    old = {(round(s['start'], 2), ' '.join(s['text'].split())): s for s in old_segments or []}
    for seg in new_segments:
        prev = old.get((round(seg['start'], 2), ' '.join(seg['text'].split())))
        if prev:
            for key in ('confidence', 'words'):
                if key in prev:
                    seg[key] = prev[key]
    return new_segments


def _validate_against_video(segments, video):
    if video.duration_seconds and segments[-1]['end'] > video.duration_seconds + 1:
        raise vtt.SubtitleFormatError(
            f'Последняя реплика заканчивается в {vtt.timestamp(segments[-1]["end"])}, '
            f'а видео длится {video.duration_display}.')


@editor_required
def editor(request, uid):
    video = get_editable_video(request.user, uid)
    if video.status != Video.Status.READY:
        raise Http404
    subs = {s.language: s for s in video.subtitles.all()}
    lang = request.GET.get('lang') or request.POST.get('language') or next(iter(subs), 'ru')
    sub = subs.get(lang)
    error = None

    if request.method == 'POST':
        if request.POST.get('action') == 'delete' and sub:
            sub.delete()
            AuditLog.log(request.user, 'subtitles_delete', video, request, language=lang)
            messages.success(request, 'Субтитры удалены.')
            return redirect('studio_subtitles', uid=video.uid)
        source_text = request.POST.get('vtt', '')
        try:
            segments = vtt.parse(source_text)
            _validate_against_video(segments, video)
        except vtt.SubtitleFormatError as exc:
            error = str(exc)
        else:
            if sub is None:
                sub = Subtitle(video=video, language=lang, source=Subtitle.Source.MANUAL)
            elif sub.source == Subtitle.Source.ASR:
                sub.source = Subtitle.Source.EDITED
            sub.set_segments(_keep_asr_details(segments, sub.segments))
            sub.save()
            if lang == 'ru':
                pipeline.requeue_glosses(video)
            AuditLog.log(request.user, 'subtitles_edit', video, request, language=lang, segments=len(segments))
            messages.success(request, f'Субтитры сохранены: {len(segments)} реплик.')
            return redirect(f'{reverse("studio_subtitles", kwargs={"uid": video.uid})}?lang={lang}')
    else:
        source_text = vtt.segments_to_vtt(sub.segments) if sub else 'WEBVTT\n\n'

    segments = sub.segments if sub else []
    asr_job = video.jobs.filter(kind=ProcessingJob.Kind.ASR).order_by('-created_at').first()
    return render(request, 'studio/subtitles.html', {
        'video': video, 'sub': sub, 'lang': lang, 'languages': LANGUAGES, 'existing': subs,
        'vtt_text': source_text, 'error': error,
        'low_count': sum(1 for s in segments if s.get('confidence', 1) < LOW_CONFIDENCE),
        'low_threshold': LOW_CONFIDENCE,
        'asr_job': asr_job, 'asr_busy': bool(asr_job and asr_job.status in ACTIVE),
        'upload_form': SubtitleUploadForm(initial={'language': lang}),
        # плеер
        'subtitles': [sub] if sub and sub.segments else [], 'resume_at': 0, 'bookmarks': None,
    })


@editor_required
@require_POST
def upload(request, uid):
    video = get_editable_video(request.user, uid)
    form = SubtitleUploadForm(request.POST, request.FILES)
    url = reverse('studio_subtitles', kwargs={'uid': video.uid})
    if not form.is_valid():
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
        return redirect(url)
    lang = form.cleaned_data['language']
    try:
        _validate_against_video(form.segments, video)
    except vtt.SubtitleFormatError as exc:
        messages.error(request, str(exc))
        return redirect(f'{url}?lang={lang}')
    sub, _ = Subtitle.objects.get_or_create(video=video, language=lang)
    sub.source = Subtitle.Source.MANUAL
    sub.model_version = ''
    sub.confidence = None
    sub.set_segments(form.segments)
    sub.save()
    if lang == 'ru':
        pipeline.requeue_glosses(video)
    AuditLog.log(request.user, 'subtitles_upload', video, request, language=lang, segments=len(form.segments))
    messages.success(request, f'Субтитры загружены: {len(form.segments)} реплик.')
    return redirect(f'{url}?lang={lang}')


@editor_required
@require_GET
def download(request, uid, lang, fmt):
    video = get_editable_video(request.user, uid)
    sub = video.subtitles.filter(language=lang).first()
    writers = {'vtt': (vtt.segments_to_vtt, 'text/vtt'), 'srt': (vtt.segments_to_srt, 'application/x-subrip'),
               'txt': (vtt.segments_to_text, 'text/plain')}
    if sub is None or fmt not in writers:
        raise Http404
    write, mime = writers[fmt]
    resp = HttpResponse(write(sub.segments), content_type=f'{mime}; charset=utf-8')
    name = f'{video.title[:80]}.{lang}.{fmt}'.replace('/', '-').replace('\\', '-')
    resp['Content-Disposition'] = content_disposition_header(as_attachment=True, filename=name)
    return resp
