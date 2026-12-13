from django.urls import path

from . import views

urlpatterns = [
    path('dayi/conversation_add', views.DayiConversationAddView.as_view()),
    path('stream/dayi/chat', views.DayiChatView.as_view()),
    path('stream/dayi/message_stop', views.DayiMessageStopView.as_view()),
    path('stream/dayi/message_retry', views.DayiMessageRetryView.as_view()),
]
