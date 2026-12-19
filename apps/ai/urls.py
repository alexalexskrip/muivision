from django.urls import path

from . import views

urlpatterns = [
    path('signs/', views.GestureDictionaryView.as_view(), name='sign_dictionary'),
]
