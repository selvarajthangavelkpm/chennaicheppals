from django.urls import path

from cms import products, views

urlpatterns = [
    path("", views.public_page, name="home"),
    path("Chennai Cheppals Website.html", views.legacy_home, name="legacy-home"),
    path("pages/<slug:slug>/", views.public_page, name="public-page"),
    path("media/<int:pk>/", views.public_media, name="public-media"),
    path("products/", products.catalog, name="catalog"),
    path("products/<int:pk>/", products.product_detail, name="product-detail"),
    path("admin/", views.dashboard, name="dashboard"),
    path("admin/login/", views.admin_login, name="login"),
    path("admin/logout/", views.admin_logout, name="logout"),
    path("admin/pages/", views.pages, name="pages"),
    path("admin/pages/<int:pk>/", views.page_edit, name="page-edit"),
    path("admin/pages/<int:pk>/preview/<int:revision>/", views.page_preview, name="page-preview"),
    path("admin/pages/<int:pk>/<slug:action>/", views.page_action, name="page-action"),
    path("admin/media/", views.media_library, name="media-library"),
    path("admin/media/<int:pk>/", views.media_edit, name="media-edit"),
    path("admin/media/<int:pk>/delete/", views.media_delete, name="media-delete"),
    path("admin/media/<int:pk>/file/", views.private_media, name="private-media"),
    path("admin/settings/", views.site_settings, name="site-settings"),
    path("admin/products/", products.admin_products, name="admin-products"),
    path("admin/products/new/", products.product_edit, name="product-create"),
    path("admin/products/<int:pk>/", products.product_edit, name="product-edit"),
    path("admin/products/<int:pk>/hide/", products.product_hide, name="product-hide"),
]
