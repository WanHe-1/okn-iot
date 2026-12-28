"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path("admin/", admin.site.urls),

    # 用户认证 API
    path("api/v1/auth/", include("apps.accounts.urls")),

    # 客户管理 API
    path("api/v1/", include("apps.customers.urls")),

    # 工单管理 API
    path("api/v1/", include("apps.workorders.urls")),

    # PCB 传感器监控页面与 API
    path("", include("apps.telemetry.urls")),

    # PCB 测试管理（工单、设备状态、测试结果、控制）
    path("", include("apps.pcbtest.urls")),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )