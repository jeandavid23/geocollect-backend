from django.urls import path

from . import views

urlpatterns = [
    path('catalog/', views.CatalogView.as_view(), name='dd_catalog'),
    path('settings/', views.SettingsView.as_view(), name='dd_settings'),
    path('analyses/', views.AnalysisListView.as_view(), name='dd_analyses'),
    path('analyses/<uuid:pk>/', views.AnalysisDetailView.as_view(), name='dd_analysis'),
    path('analyses/<uuid:pk>/status/', views.AnalysisStatusView.as_view(), name='dd_analysis_status'),
    path('analyses/<uuid:pk>/decisions/', views.DecisionView.as_view(), name='dd_decisions'),
    path('analyses/<uuid:pk>/whisp-export/', views.WhispExportView.as_view(), name='dd_whisp_export'),
    path('analyses/<uuid:pk>/whisp-import/', views.WhispImportView.as_view(), name='dd_whisp_import'),
    path('analyses/<uuid:pk>/livrables/<str:kind>/', views.DeliverableView.as_view(), name='dd_deliverable'),
    path('analyses/<uuid:pk>/historique/', views.HistoryView.as_view(), name='dd_history'),
    path('analyses/<uuid:pk>/historique/planche/', views.HistoryPlancheView.as_view(), name='dd_history_planche'),
    path('analyses/<uuid:pk>/validation/', views.ValidationView.as_view(), name='dd_validation'),
    path('analyses/<uuid:pk>/validation/fichiers/<str:kind>/', views.ValidationFileView.as_view(), name='dd_validation_file'),
    path('analyses/<uuid:pk>/validation/reponses/', views.ValidationAnswersView.as_view(), name='dd_validation_answers'),
]
