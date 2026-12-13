from django.db import models


class ClientPlatform(models.TextChoices):
    PC = 'pc', 'PC端'
    MP = 'mp', '小程序'
