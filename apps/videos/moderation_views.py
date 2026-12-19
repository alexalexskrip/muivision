"""Раздел модератора: очередь проверки, проверка видео и сурдоперевода, история решений."""

from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.permissions import role_required
from apps.ai.models import SignTrack

from . import moderation
from .models import ModerationReview, ProcessingJob, Video

moderator_required = role_required('moderator', 'admin')

TABS = [
    ('pending', 'Ждут проверки'),
    ('signs', 'Сурдоперевод'),
    ('needs_fix', 'На доработке'),
    ('rejected', 'Отклонённые'),
    ('history', 'История решений'),
]


class DecisionForm(forms.Form):
    decision = forms.ChoiceField(label='Решение', choices=ModerationReview.Decision.choices, widget=forms.RadioSelect)
    comment = forms.CharField(
        label='Комментарий для автора', required=False, max_length=2000,
        widget=forms.Textarea(attrs={'rows': 4, 'class': 'field__input'}),
        help_text='Обязателен, если видео отклонено или требует исправлений: что именно исправить, с таймкодами',
    )
    approve_sign = forms.BooleanField(label='Утвердить и дорожку сурдоперевода', required=False, initial=True)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('decision') != ModerationReview.Decision.APPROVED and not cleaned.get('comment', '').strip():
            self.add_error('comment', 'Напишите автору, что нужно исправить.')
        return cleaned


def _base():
    return Video.objects.select_related('uploaded_by', 'lesson__course', 'category')


@moderator_required
def queue(request):
    tab = request.GET.get('tab', 'pending')
    if tab not in dict(TABS):
        tab = 'pending'
    ctx = {'tab': tab, 'tabs': TABS}
    if tab == 'history':
        qs = ModerationReview.objects.select_related('video', 'moderator').order_by('-created_at')
        if request.GET.get('mine'):
            qs = qs.filter(moderator=request.user)
        ctx['page_obj'] = Paginator(qs, 30).get_page(request.GET.get('page'))
    else:
        if tab == 'pending':
            qs = moderation.pending_videos().order_by('created_at')
        elif tab == 'signs':
            qs = Video.objects.filter(pk__in=moderation.pending_sign_tracks().values('video')) \
                .exclude(moderation_status=Video.Moderation.PENDING).order_by('updated_at')
        else:
            qs = Video.objects.filter(moderation_status=tab).order_by('-updated_at')
        qs = qs.select_related('uploaded_by', 'lesson__course', 'category').annotate(
            review_count=Count('reviews', distinct=True),
            sign_review=Count('sign_tracks', filter=Q(sign_tracks__status=SignTrack.Status.REVIEW), distinct=True),
        )
        ctx['page_obj'] = Paginator(qs, 20).get_page(request.GET.get('page'))
        ctx['processing'] = Video.objects.filter(
            moderation_status=Video.Moderation.PENDING,
            status__in=[Video.Status.UPLOADED, Video.Status.PROCESSING]).count()
    return render(request, 'moderation/queue.html', ctx)


def _review_context(video, user):
    from . import selectors
    subtitles = sorted(video.subtitles.exclude(segments=[]), key=lambda s: s.language != 'ru')
    sub_info = []
    for s in subtitles:
        low = sum(1 for seg in s.segments if seg.get('confidence') is not None and seg['confidence'] < 0.6)
        sub_info.append({'sub': s, 'count': len(s.segments), 'low': low})
    track = video.sign_tracks.filter(is_default=True).first()
    gloss_job = video.jobs.filter(kind=ProcessingJob.Kind.GLOSS, status=ProcessingJob.Status.DONE) \
        .order_by('-created_at').first()
    return {
        'video': video, 'preview': True,
        'subtitles': subtitles, 'sub_info': sub_info,
        'transcript': subtitles[0] if subtitles else None,
        'track': track, 'gloss_metrics': gloss_job.metrics if gloss_job else {},
        'sign_track': selectors.visible_sign_track(user, video),
        'signer_url': selectors.signer_url(video),
        'reviews': video.reviews.select_related('moderator'),
        'tags': video.tags.all(),
    }


@moderator_required
def review(request, uid):
    video = get_object_or_404(_base(), uid=uid)
    if request.method == 'POST':
        form = DecisionForm(request.POST)
        if form.is_valid():
            if video.status != Video.Status.READY and form.cleaned_data['decision'] == ModerationReview.Decision.APPROVED:
                messages.error(request, 'Видео ещё не обработано — одобрить его нельзя.')
                return redirect('moderation_review', uid=video.uid)
            r = moderation.decide(video, request.user, form.cleaned_data['decision'], form.cleaned_data['comment'],
                                  form.cleaned_data['approve_sign'], request)
            messages.success(request, f'«{video.title}»: {r.get_decision_display().lower()}'
                             + (', сурдоперевод утверждён' if r.sign_approved else '') + '.')
            nxt = moderation.pending_videos().exclude(pk=video.pk).order_by('created_at').first()
            return redirect('moderation_review', uid=nxt.uid) if nxt and request.POST.get('next') else redirect('moderation')
    else:
        form = DecisionForm()
    ctx = _review_context(video, request.user)
    ctx.update(form=form, position=_position(video))
    return render(request, 'moderation/review.html', ctx)


def _position(video):
    """«3 из 7» — место видео в очереди ожидающих."""
    ids = list(moderation.pending_videos().order_by('created_at').values_list('pk', flat=True))
    return (ids.index(video.pk) + 1, len(ids)) if video.pk in ids else None


@moderator_required
@require_POST
def approve_sign(request, uid):
    video = get_object_or_404(_base(), uid=uid, moderation_status=Video.Moderation.APPROVED)
    if not moderation.pending_sign_tracks().filter(video=video).exists():
        messages.info(request, 'Дорожка сурдоперевода уже утверждена или ещё не построена.')
    else:
        moderation.approve_sign_only(video, request.user, request)
        messages.success(request, f'Сурдоперевод «{video.title}» утверждён и виден студентам.')
    if request.POST.get('back') == 'review':
        return redirect('moderation_review', uid=video.uid)
    return redirect(f'{reverse("moderation")}?tab=signs')
