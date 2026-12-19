"""Расчёт метрик аналитики и отчёты для руководства.

Область видимости задаётся набором видео: администратор видит все, преподаватель — свои.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Avg, Count, F, FloatField, Q, Sum
from django.db.models.functions import Cast, TruncDate
from django.utils import timezone

from apps.ai.models import SignTrack, Subtitle
from apps.catalog.models import Course, Institute, Lesson
from apps.videos.models import ProcessingJob, Progress, Video

from .models import VideoView

PERIODS = [(7, '7 дней'), (30, '30 дней'), (90, '90 дней'), (365, 'год')]
LOW_CONFIDENCE = 0.6


@dataclass
class Period:
    days: int
    start: date
    end: date

    @classmethod
    def last(cls, days):
        days = days if days in dict(PERIODS) else 30
        end = timezone.localdate()
        return cls(days, end - timedelta(days=days - 1), end)

    def dates(self):
        return [self.start + timedelta(days=i) for i in range(self.days)]


def views_in(videos, period):
    return VideoView.objects.filter(video__in=videos, date__gte=period.start, date__lte=period.end)


def _pct(part, whole):
    return round(100 * part / whole) if whole else 0


# ---------- Просмотры и вовлечённость ----------

def overview(videos, period):
    views = views_in(videos, period)
    agg = views.aggregate(
        total=Count('id'), seconds=Sum('watched_seconds'),
        viewers=Count('user', distinct=True), guests=Count('id', filter=Q(user__isnull=True)),
        sign=Count('id', filter=Q(sign_on=True)), captions=Count('id', filter=Q(captions_on=True)),
    )
    total = agg['total'] or 0
    completion = views.filter(video__duration_seconds__gt=0, watched_seconds__gt=0).aggregate(
        c=Avg(Cast(F('max_position'), FloatField()) / F('video__duration_seconds')))['c']
    # вовлечённость: просмотры, где посмотрели хотя бы 30 секунд
    engaged = views.filter(watched_seconds__gte=30).count()
    prev = Period(period.days, period.start - timedelta(days=period.days), period.start - timedelta(days=1))
    prev_total = views_in(videos, prev).count()
    return {
        'views': total,
        'views_change': (round(100 * (total - prev_total) / prev_total) if prev_total else None),
        'viewers': agg['viewers'] or 0,
        'guest_views': agg['guests'] or 0,
        'hours': round((agg['seconds'] or 0) / 3600, 1),
        'avg_minutes': round((agg['seconds'] or 0) / 60 / total, 1) if total else 0,
        'completion': round(100 * min(completion or 0, 1)),
        'engaged': _pct(engaged, total),
        'sign_share': _pct(agg['sign'] or 0, total),
        'captions_share': _pct(agg['captions'] or 0, total),
    }


def daily(videos, period):
    """Просмотры и часы просмотра по дням — с нулями для дней без просмотров."""
    rows = {r['date']: r for r in views_in(videos, period).values('date').annotate(
        n=Count('id'), s=Sum('watched_seconds'), sign=Count('id', filter=Q(sign_on=True)))}
    return [{'date': d, 'views': rows.get(d, {}).get('n', 0),
             'hours': round((rows.get(d, {}).get('s') or 0) / 3600, 2),
             'sign': rows.get(d, {}).get('sign', 0)} for d in period.dates()]


def per_video(videos, period, limit=None):
    qs = videos.annotate(
        p_views=Count('views', filter=Q(views__date__gte=period.start, views__date__lte=period.end)),
        p_viewers=Count('views__user', distinct=True,
                        filter=Q(views__date__gte=period.start, views__date__lte=period.end)),
        p_seconds=Sum('views__watched_seconds', filter=Q(views__date__gte=period.start, views__date__lte=period.end)),
        p_far=Avg('views__max_position', filter=Q(views__date__gte=period.start, views__date__lte=period.end,
                                                   views__watched_seconds__gt=0)),
        p_sign=Count('views', filter=Q(views__date__gte=period.start, views__date__lte=period.end,
                                       views__sign_on=True)),
    ).select_related('lesson__course').order_by('-p_views', 'title')
    rows = []
    for v in qs[:limit] if limit else qs:
        rows.append({
            'video': v, 'views': v.p_views, 'viewers': v.p_viewers,
            'hours': round((v.p_seconds or 0) / 3600, 1),
            'completion': round(100 * min((v.p_far or 0) / v.duration_seconds, 1)) if v.duration_seconds and v.p_far else 0,
            'sign_share': _pct(v.p_sign, v.p_views),
        })
    return rows


def retention(video, period=None):
    """Кривая удержания: какая доля просмотров дошла до каждой точки видео (шаг 5 %)."""
    views = video.views.filter(watched_seconds__gt=0)
    if period:
        views = views.filter(date__gte=period.start, date__lte=period.end)
    positions = list(views.values_list('max_position', flat=True))
    d = video.duration_seconds or 0
    if not positions or not d:
        return []
    n = len(positions)
    return [{'pct': p, 'second': round(d * p / 100), 'share': round(100 * sum(1 for x in positions if x >= d * p / 100) / n)}
            for p in range(0, 101, 5)]


# ---------- Доступность и качество ИИ ----------

def accessibility(videos):
    published = videos.filter(is_published=True, status=Video.Status.READY,
                              moderation_status=Video.Moderation.APPROVED)
    total = published.count()
    with_track = published.filter(sign_tracks__status=SignTrack.Status.READY).values('pk')
    with_sign = published.filter(Q(pk__in=with_track) | Q(ai_mode=Video.AIMode.MANUAL, signer_file__gt='')).count()
    with_subs = published.filter(subtitles__isnull=False).exclude(subtitles__segments=[]).distinct().count()
    return {'published': total, 'with_sign': with_sign, 'sign_share': _pct(with_sign, total),
            'with_subtitles': with_subs, 'subtitles_share': _pct(with_subs, total),
            'without_sign': total - with_sign}


def asr_quality(videos):
    subs = Subtitle.objects.filter(video__in=videos).exclude(segments=[])
    by_source = dict(subs.values_list('source').annotate(n=Count('id')))
    total = sum(by_source.values())
    segments = low = 0
    confidences = []
    for segs, conf in subs.filter(source__in=['asr', 'edited']).values_list('segments', 'confidence'):
        if conf is not None:
            confidences.append(conf)
        for s in segs:
            c = s.get('confidence')
            if c is not None:
                segments += 1
                low += c < LOW_CONFIDENCE
    return {
        'tracks': total,
        'asr': by_source.get('asr', 0), 'edited': by_source.get('edited', 0), 'manual': by_source.get('manual', 0),
        'edited_share': _pct(by_source.get('edited', 0), by_source.get('asr', 0) + by_source.get('edited', 0)),
        'avg_confidence': round(sum(confidences) / len(confidences), 2) if confidences else None,
        'segments': segments, 'low_share': _pct(low, segments),
    }


def sign_quality(videos):
    tracks = SignTrack.objects.filter(video__in=videos, is_default=True).exclude(glosses=[])
    statuses = dict(tracks.values_list('status').annotate(n=Count('id')))
    coverage = []
    for v in videos.filter(sign_tracks__in=tracks).distinct():
        job = v.jobs.filter(kind=ProcessingJob.Kind.GLOSS, status=ProcessingJob.Status.DONE,
                            metrics__coverage__isnull=False).order_by('-created_at').first()
        if job:
            coverage.append(job.metrics['coverage'])
    # покрытие по самим дорожкам, если задач нет (демо-данные)
    if not coverage:
        for glosses in tracks.values_list('glosses', flat=True):
            n = len(glosses)
            if n:
                coverage.append(sum(1 for g in glosses if g.get('kind') in ('sign', 'number', 'marker')) / n)
    total = sum(statuses.values())
    return {
        'tracks': total, 'ready': statuses.get(SignTrack.Status.READY, 0),
        'review': statuses.get(SignTrack.Status.REVIEW, 0),
        'edited_share': _pct(tracks.filter(edited_manually=True).count(), total),
        'coverage': round(100 * sum(coverage) / len(coverage)) if coverage else None,
    }


def ai_load(videos, period):
    jobs = ProcessingJob.objects.filter(video__in=videos, created_at__date__gte=period.start,
                                        created_at__date__lte=period.end)
    rows = []
    for kind, label in ProcessingJob.Kind.choices:
        qs = jobs.filter(kind=kind)
        n = qs.count()
        if not n:
            continue
        done = qs.filter(status=ProcessingJob.Status.DONE)
        durations = [j.metrics.get('seconds') for j in done.only('metrics') if j.metrics.get('seconds') is not None]
        audio = [j.metrics.get('audio_seconds') for j in done.only('metrics') if j.metrics.get('audio_seconds')]
        rtf = [j.metrics.get('realtime_factor') for j in done.only('metrics') if j.metrics.get('realtime_factor')]
        rows.append({
            'kind': kind, 'label': label, 'total': n, 'done': done.count(),
            'failed': qs.filter(status=ProcessingJob.Status.FAILED).count(),
            'avg_seconds': round(sum(durations) / len(durations), 1) if durations else None,
            'busy_minutes': round(sum(durations) / 60, 1) if durations else 0,
            'audio_minutes': round(sum(audio) / 60, 1) if audio else None,
            'realtime_factor': round(sum(rtf) / len(rtf), 2) if rtf else None,
        })
    per_day = {r['d']: r for r in jobs.filter(status=ProcessingJob.Status.DONE).annotate(d=TruncDate('created_at'))
               .values('d').annotate(n=Count('id'))}
    busy = {}
    for j in jobs.filter(status=ProcessingJob.Status.DONE).only('created_at', 'metrics'):
        d = timezone.localdate(j.created_at)
        busy[d] = busy.get(d, 0) + (j.metrics.get('seconds') or 0)
    queue = ProcessingJob.objects.filter(video__in=videos, status__in=[ProcessingJob.Status.QUEUED,
                                                                         ProcessingJob.Status.RUNNING])
    return {
        'rows': rows,
        'daily': [{'date': d, 'jobs': per_day.get(d, {}).get('n', 0), 'minutes': round(busy.get(d, 0) / 60, 1)}
                  for d in period.dates()],
        'queued': queue.filter(status=ProcessingJob.Status.QUEUED).count(),
        'running': queue.filter(status=ProcessingJob.Status.RUNNING).count(),
        'failed_total': sum(r['failed'] for r in rows), 'total': sum(r['total'] for r in rows),
    }


# ---------- Отчёты: институты, курсы, уроки, прогресс ----------

def institutes_stats():
    """Запрос 1.1: пользователи и курсы по институтам."""
    return list(Institute.objects.annotate(
        user_count=Count('users', distinct=True), course_count=Count('courses', distinct=True),
    ).order_by('-user_count', 'name').values('name', 'user_count', 'course_count'))


def active_courses(courses=None):
    """Запрос 1.2: активные курсы с числом уроков."""
    qs = (courses if courses is not None else Course.objects.all()).filter(status=Course.Status.ACTIVE)
    return list(qs.annotate(lesson_count=Count('lessons', distinct=True),
                            video_count=Count('lessons__videos', distinct=True))
              .order_by('-lesson_count', 'title')
              .values('pk', 'title', 'institute__name', 'teacher__last_name', 'teacher__first_name',
                      'lesson_count', 'video_count'))


def top_lessons(videos, limit=5):
    """Запрос 4.1: самые просматриваемые уроки (досмотренные до конца)."""
    return list(Lesson.objects.filter(videos__in=videos)
                .annotate(view_count=Count('videos__progress', filter=Q(videos__progress__status=Progress.Status.WATCHED),
                                           distinct=True))
                .filter(view_count__gt=0).order_by('-view_count', 'course__title', 'order_num')
                .values('title', 'course__title', 'order_num', 'view_count')[:limit])


def completion_by_video(videos):
    """Запрос 4.2: средняя позиция просмотра и процент досмотра по каждому видео (из таблицы progress)."""
    rows = (videos.filter(duration_seconds__gt=0, progress__isnull=False)
            .annotate(avg_pos=Avg('progress__current_position_seconds'), learners=Count('progress', distinct=True),
                      watched=Count('progress', filter=Q(progress__status=Progress.Status.WATCHED), distinct=True))
            .order_by('title'))
    out = [{'video': v, 'lesson': v.lesson, 'avg_position': round(v.avg_pos or 0), 'duration': v.duration_seconds,
            'learners': v.learners, 'watched': v.watched,
            'completion': round(100 * min((v.avg_pos or 0) / v.duration_seconds, 1), 1)} for v in rows]
    return sorted(out, key=lambda r: -r['completion'])


def student_progress(teacher_courses):
    """Запрос 2.1: прогресс студентов по урокам курсов преподавателя."""
    return list(Progress.objects.filter(video__lesson__course__in=teacher_courses)
                .select_related('user', 'video__lesson__course')
                .order_by('video__lesson__course__title', 'video__lesson__order_num', 'user__last_name'))


def demo_share(videos, period):
    """Сколько просмотров в выборке — демонстрационные (сгенерированы командой seed_analytics)."""
    return views_in(videos, period).filter(is_synthetic=True).count()
