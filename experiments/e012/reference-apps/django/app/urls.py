from django.urls import path

from app import views

urlpatterns = [
    path("healthz", views.health),
    path("v1/items", views.items),
    path("v1/items/<str:item_id>", views.item_detail),
    path("v1/items/<str:item_id>/rebuild", views.rebuild),
]
