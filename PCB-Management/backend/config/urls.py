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
]

# 开发环境下提供测试计划文件访问
if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )
