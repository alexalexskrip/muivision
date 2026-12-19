"""Панели аналитики: администратор — по всей системе, преподаватель — по своим видео."""

import csv

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.formats import date_format

from apps.accounts.models import AuditLog
from apps.accounts.permissions import role_required
from apps.catalog.models import Course
from apps.videos.models import Video

from . import charts, metrics

admin_required = role_required('admin')
teacher_required = role_required('teacher', 'admin')


def _period(request):
    try:
        return metrics.Period.last(int(request.GET.get('days', 30)))
    except ValueError:
        return metrics.Period.last(30)


def _teacher_videos(user):
    return Video.objects.filter(uploaded_by=user)


def _teacher_courses(user):
    return Course.objects.filter(teacher=user)


def _views_chart(rows):
    return charts.bars(
        rows, 'views', 'Просмотры по дням',
        tip=lambda r: f'{date_format(r["date"], "j E, D")}: {r["views"]} просм., {str(r["hours"]).replace(".", ",")} ч'
                      + (f', с сурдопереводом {r["sign"]}' if r['sign'] else ''))


@admin_required
def dashboard(request):
    period = _period(request)
    videos = Video.objects.all()
    days = metrics.daily(videos, period)
    load = metrics.ai_load(videos, period)
    ctx = {
        'period': period, 'periods': metrics.PERIODS, 'scope': 'admin',
        'overview': metrics.overview(videos, period),
        'daily': days, 'views_chart': _views_chart(days),
        'access': metrics.accessibility(videos),
        'asr': metrics.asr_quality(videos), 'sign': metrics.sign_quality(videos),
        'load': load,
        'load_chart': charts.bars(load['daily'], 'minutes', 'Время работы ИИ-модуля по дням, минут', unit='',
                                  tip=lambda r: f'{date_format(r["date"], "j E")}: {r["jobs"]} задач, '
                                                f'{str(r["minutes"]).replace(".", ",")} мин'),
        'top_videos': metrics.per_video(videos.filter(status=Video.Status.READY), period, limit=10),
        'institutes': metrics.institutes_stats(),
        'courses': metrics.active_courses(),
        'top_lessons': metrics.top_lessons(videos),
        'completion': metrics.completion_by_video(videos)[:15],
        'demo_views': metrics.demo_share(videos, period),
        'audit': AuditLog.objects.select_related('user')[:15],
        'meter': charts.meter,
    }
    return render(request, 'analytics/dashboard.html', ctx)


@teacher_required
def teacher_dashboard(request):
    period = _period(request)
    videos = _teacher_videos(request.user)
    days = metrics.daily(videos, period)
    progress = metrics.student_progress(_teacher_courses(request.user))
    ctx = {
        'period': period, 'periods': metrics.PERIODS, 'scope': 'teacher',
        'overview': metrics.overview(videos, period),
        'daily': days, 'views_chart': _views_chart(days),
        'access': metrics.accessibility(videos),
        'asr': metrics.asr_quality(videos), 'sign': metrics.sign_quality(videos),
        'per_video': metrics.per_video(videos, period),
        'top_lessons': metrics.top_lessons(videos),
        'progress': progress[:200], 'progress_total': len(progress),
        'demo_views': metrics.demo_share(videos, period),
    }
    return render(request, 'analytics/teacher.html', ctx)


@teacher_required
def video_detail(request, uid):
    qs = Video.objects.select_related('lesson__course')
    if request.user.role != 'admin':
        qs = qs.filter(uploaded_by=request.user)
    video = get_object_or_404(qs, uid=uid)
    period = _period(request)
    one = Video.objects.filter(pk=video.pk)
    days = metrics.daily(one, period)
    curve = metrics.retention(video, period)
    points = [(p['pct'], p['share'], f'{p["pct"]} % видео ({p["second"] // 60}:{p["second"] % 60:02}): '
                                      f'досмотрели {p["share"]} % зрителей') for p in curve]
    # самые «теряющие» участки: где удержание падает сильнее всего
    drops = sorted(({'from': a['second'], 'to': b['second'], 'drop': a['share'] - b['share']}
                    for a, b in zip(curve, curve[1:])), key=lambda d: -d['drop'])[:3]
    ctx = {
        'video': video, 'period': period, 'periods': metrics.PERIODS,
        'overview': metrics.overview(one, period),
        'daily': days, 'views_chart': _views_chart(days),
        'curve': curve, 'drops': [d for d in drops if d['drop'] > 0],
        'retention_chart': charts.line(points, 'Удержание зрителей по ходу видео', 'доля видео'),
        'demo_views': metrics.demo_share(one, period),
    }
    return render(request, 'analytics/video.html', ctx)


# ---------- Экспорт CSV ----------

def _csv(filename, header, rows):
    # UTF-8 с BOM и «;» — так файл сразу открывается в Excel с русской локалью
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="{filename}-{timezone.localdate():%Y-%m-%d}.csv"'
    resp.write('﻿')
    w = csv.writer(resp, delimiter=';')
    w.writerow(header)
    for r in rows:
        w.writerow(['' if v is None else v for v in r])
    return resp


ADMIN_REPORTS = {'institutes', 'courses', 'ai_load'}


@teacher_required
def export(request, report):
    is_admin = request.user.role == 'admin' or request.user.is_superuser
    if report in ADMIN_REPORTS and not is_admin:
        raise Http404
    period = _period(request)
    videos = Video.objects.all() if is_admin and request.GET.get('scope') != 'own' else _teacher_videos(request.user)
    span = f'{period.start:%d.%m.%Y}–{period.end:%d.%m.%Y}'

    if report == 'daily':
        return _csv('views-by-day', ['Дата', 'Просмотры', 'Часы просмотра', 'С сурдопереводом'],
                    [(f'{r["date"]:%d.%m.%Y}', r['views'], str(r['hours']).replace('.', ','), r['sign'])
                     for r in metrics.daily(videos, period)])
    if report == 'videos':
        return _csv('videos', ['Видео', 'Курс', f'Просмотры ({span})', 'Зрители (вошедшие)', 'Часы',
                               'Досмотр, %', 'С сурдопереводом, %'],
                    [(r['video'].title, r['video'].lesson.course.title if r['video'].lesson else '', r['views'],
                      r['viewers'], str(r['hours']).replace('.', ','), r['completion'], r['sign_share'])
                     for r in metrics.per_video(videos, period)])
    if report == 'completion':
        return _csv('completion', ['Видео', 'Урок', 'Средняя позиция, с', 'Длительность, с', 'Учащихся',
                                   'Досмотрели', 'Досмотр, %'],
                    [(r['video'].title, r['lesson'].title if r['lesson'] else '', r['avg_position'], r['duration'],
                      r['learners'], r['watched'], str(r['completion']).replace('.', ','))
                     for r in metrics.completion_by_video(videos)])
    if report == 'top_lessons':
        return _csv('top-lessons', ['Урок', 'Курс', 'Досмотрели до конца'],
                    [(f'{r["order_num"]}. {r["title"]}', r['course__title'], r['view_count'])
                     for r in metrics.top_lessons(videos, limit=50)])
    if report == 'progress':
        courses = Course.objects.all() if is_admin and request.GET.get('scope') != 'own' else _teacher_courses(request.user)
        return _csv('student-progress', ['Курс', 'Урок', 'Видео', 'Фамилия', 'Имя', 'Статус', 'Позиция, с',
                                         'Длительность, с', 'Последний просмотр'],
                    [(p.video.lesson.course.title, p.video.lesson.title, p.video.title, p.user.last_name,
                      p.user.first_name, p.get_status_display(), p.current_position_seconds,
                      p.video.duration_seconds or '', f'{timezone.localtime(p.last_watched_at):%d.%m.%Y %H:%M}')
                     for p in metrics.student_progress(courses)])
    if report == 'institutes':
        return _csv('institutes', ['Институт', 'Пользователей', 'Курсов'],
                    [(r['name'], r['user_count'], r['course_count']) for r in metrics.institutes_stats()])
    if report == 'courses':
        return _csv('active-courses', ['Курс', 'Институт', 'Преподаватель', 'Уроков', 'Видео'],
                    [(r['title'], r['institute__name'], f'{r["teacher__last_name"]} {r["teacher__first_name"]}',
                      r['lesson_count'], r['video_count']) for r in metrics.active_courses()])
    if report == 'ai_load':
        load = metrics.ai_load(videos, period)
        return _csv('ai-load', ['Задача', 'Всего', 'Готово', 'Ошибок', 'Среднее время, с', 'Занятость, мин',
                                'Аудио, мин', 'Скорость к реальному времени'],
                    [(r['label'], r['total'], r['done'], r['failed'], r['avg_seconds'], r['busy_minutes'],
                      r['audio_minutes'], r['realtime_factor']) for r in load['rows']])
    raise Http404
