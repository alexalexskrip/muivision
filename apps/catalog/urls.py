from django.urls import path

from . import studio_views, views

urlpatterns = [
    # Кабинет преподавателя: курсы и уроки
    path('studio/courses/', studio_views.courses, name='studio_courses'),
    path('studio/courses/new/', studio_views.course_create, name='studio_course_create'),
    path('studio/courses/<int:pk>/', studio_views.course_detail, name='studio_course'),
    path('studio/courses/<int:pk>/delete/', studio_views.course_delete, name='studio_course_delete'),
    path('studio/courses/<int:pk>/lessons/add/', studio_views.lesson_add, name='studio_lesson_add'),
    path('studio/lessons/<int:pk>/', studio_views.lesson_edit, name='studio_lesson_edit'),
    path('studio/lessons/<int:pk>/delete/', studio_views.lesson_delete, name='studio_lesson_delete'),
    path('studio/lessons/<int:pk>/move/', studio_views.lesson_move, name='studio_lesson_move'),

    path('', views.HomeView.as_view(), name='home'),
    path('search/', views.SearchView.as_view(), name='search'),
    path('category/<slug:slug>/', views.CategoryView.as_view(), name='category'),
    path('institute/<int:pk>/', views.InstituteView.as_view(), name='institute'),
    path('course/<int:pk>/', views.CourseDetailView.as_view(), name='course_detail'),
    path('course/<int:pk>/subscribe/', views.toggle_subscription, name='course_subscribe'),
]
