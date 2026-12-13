from celery import shared_task


@shared_task(queue='message_task')
def tag_mp_shuati_topic_task(zz_message_id: int):
    from app.services.chat_app2_topic_service import ChatApp2TopicService
    ChatApp2TopicService.classify_and_save_mp_shuati(zz_message_id)
