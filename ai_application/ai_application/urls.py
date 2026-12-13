from django.urls import path, include

urlpatterns = [
    path('web_api/zhizhou_pro/', include('zhizhou_pro.web_api.urls')),
]
