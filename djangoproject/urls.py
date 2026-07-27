"""
URL configuration for djangoproject project.

Only JSON API endpoints no admin, no HTML views.
"""

from django.urls import include, path

urlpatterns = [
    path("api/", include("items.urls")),
]
