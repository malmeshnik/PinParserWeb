from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.conf import settings


# Create your models here.
class TaskStatus(models.TextChoices):
    PENDING = "pending", _("Ожидает")
    RUNNING = "running", _("В процессе")
    WAITING_UNIQUENESS = "waiting_uniqueness", _("Ожидает уникализации")
    UNIQUENESS = "uniqueness", _("Уникализация")
    DONE = "done", _("Выполнено")
    ERROR = "error", _("Ошибка")
    STOPPED = "stopped", _("Остановлено")


class AutoPostStatus(models.TextChoices):
    IDLE = "idle", _("Не активен")
    RUNNING = "running", _("Постинг")
    PAUSED = "paused", _("На паузе")
    COMPLETED = "completed", _("Завершено")
    ERROR = "error", _("Ошибка")


class PostQueueStatus(models.TextChoices):
    PENDING = "pending", _("Ожидает")
    POSTED = "posted", _("Опубликовано")
    FAILED = "failed", _("Ошибка")
    SKIPPED = "skipped", _("Пропущено")


def get_default_uniqueness_config():
    from apps.uniqueness.models import UniquenessConfig

    # Лише id: функцію викликають і міграції, коли в БД ще немає новіших колонок моделі
    return (
        UniquenessConfig.objects
        .filter(is_active=True)
        .order_by("id")
        .values_list("id", flat=True)
        .first()
    )

class ParseTask(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tasks",
        verbose_name=_("Владелец"),
        null=True,
        blank=True
    )
    name = models.CharField(max_length=255, verbose_name=_("Название задания"))
    keywords = models.JSONField(verbose_name=_("Ключевые слова"), default=list)
    annotation_filter_words = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("Фильтр по аннотации"),
        help_text=_("Слова через запятую, если аннотация не содержит эти слова, пин будет пропущен")
    )

    status = models.CharField(
        max_length=20,
        choices=TaskStatus.choices,
        default=TaskStatus.PENDING,
        verbose_name=_("Статус задания"),
    )

    threads = models.PositiveSmallIntegerField(
        default=3, verbose_name=_("Количество потоков")
    )
    use_uniqueness = models.BooleanField(
        default=True, verbose_name=_("Использовать уникальность")
    )
    uniqueness_config = models.ForeignKey(
        "uniqueness.UniquenessConfig",
        on_delete=models.SET_NULL,
        related_name="parse_task",
        null=True,
        blank=True,
        default=get_default_uniqueness_config,
        verbose_name=_("Конфиг уникализации")
    )
    auto_sheet_name = models.BooleanField(
        default=True, verbose_name=_("Автоматическое название таблицы")
    )

    table_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("Название таблицы результатов"),
    )

    export_file = models.FileField(
        upload_to="exports/",
        null=True,
        blank=True,
        verbose_name=_("Файл экспорта")
    )

    celery_task_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("ID Celery задачи"),
        db_index=True,
    )

    total_urls = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Найдено Пинов"),
    )

    processed_urls = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Собрано Пинов"),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Дата создания"))
    started_at = models.DateTimeField(
        blank=True, null=True, verbose_name=_("Дата начала")
    )
    finished_at = models.DateTimeField(
        blank=True, null=True, verbose_name=_("Дата завершения")
    )

    error_message = models.TextField(
        blank=True, null=True, verbose_name=_("Сообщение об ошибке")
    )

    class Meta:
        verbose_name = _("Задание парсинга")
        verbose_name_plural = _("Задания парсинга")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["-created_at"]),
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["owner", "-created_at"]),
        ]

    def __str__(self):
        return _("Задание №%(id)s - %(name)s") % {"id": self.id, "name": self.name}
    
    def mark_running(self, celery_task_id: str):
        self.status = TaskStatus.RUNNING
        self.celery_task_id = celery_task_id
        # При перезапуску вже збережені піни не створюються повторно,
        # тому лічильник стартує з їх фактичної кількості
        self.processed_urls = self.results.count()
        self.total_urls = 0
        self.error_message = ''
        self.started_at = timezone.now()
        self.finished_at = None
        self.save(update_fields=[
            "status", "celery_task_id", "started_at", "finished_at",
            "error_message", "processed_urls", "total_urls",
        ])

    def mark_success(self):
        self.status = TaskStatus.DONE
        self.finished_at = timezone.now()
        self.celery_task_id = None
        self.save(update_fields=[
            "status", "finished_at", "celery_task_id"
        ])

    def mark_failed(self, error: str):
        self.status = TaskStatus.ERROR
        self.error_message = error[:5000]
        self.finished_at = timezone.now()
        self.celery_task_id = None
        self.save(update_fields=[
            "status", "error_message", "finished_at", "celery_task_id"
        ])

    def add_note(self, message: str):
        """Записує некритичну помилку (частина пінів не оброблена), не змінюючи статус."""
        from loguru import logger
        logger.bind(db=True, task_id=self.id).warning(message)

        note = f"{self.error_message}\n{message}" if self.error_message else message
        self.error_message = note[:5000]
        self.save(update_fields=["error_message"])

    def mark_wait_uniqueness(self):
        self.status = TaskStatus.WAITING_UNIQUENESS
        self.save(update_fields=['status'])


DEFAULT_AUTOPOST_PROMPT = (
    "Uniquify the following Pinterest pin content. Return ONLY a JSON object with 'title' and 'description' keys.\n\n"
    "Original Title: {{title}}\n"
    "Original Description: {{description}}\n"
    "Alt Text: {{alt_text}}\n"
    "Annotation: {{annotation}}\n\n"
    "CRITICAL RULES:\n"
    "1. Rewrite title and description to make them 100% unique, engaging, and clicking.\n"
    "2. Keep the EXACT SAME LANGUAGE as the input text (e.g. if input is Ukrainian, output Ukrainian).\n"
    "3. Return ONLY valid JSON, do not include markdown blocks like ```json, no explanations."
)


class AIProvider(models.TextChoices):
    GROQ = "groq", "Groq"
    OPENAI = "openai", "OpenAI (ChatGPT)"


class ReasoningEffort(models.TextChoices):
    OFF = "off", _("Не думать (самый дешёвый)")
    LOW = "low", _("Немного (low)")
    MEDIUM = "medium", _("Средне (medium)")
    HIGH = "high", _("Много (high)")
    DEFAULT = "default", _("По умолчанию модели")


class AutoPostUniquenessConfig(models.Model):
    """Настройки уникализации пинов через AI (Groq или OpenAI) перед автопостингом."""

    name = models.CharField(max_length=255, verbose_name=_("Название"))
    is_active = models.BooleanField(default=True, verbose_name=_("Активен"))

    provider = models.CharField(
        max_length=20,
        choices=AIProvider.choices,
        default=AIProvider.GROQ,
        verbose_name=_("Провайдер"),
    )
    api_key = models.CharField(
        max_length=255,
        verbose_name=_("API ключ"),
        help_text=_("Groq: ключ gsk_..., OpenAI: ключ sk-..."),
    )
    model = models.CharField(
        max_length=100,
        default="qwen/qwen3.6-27b",
        verbose_name=_("Модель"),
        help_text=_("Groq: например qwen/qwen3.8-27b, openai/gpt-oss-120b. OpenAI: например gpt-4o-mini, gpt-4.1-mini"),
    )

    reasoning_effort = models.CharField(
        max_length=20,
        choices=ReasoningEffort.choices,
        default=ReasoningEffort.OFF,
        verbose_name=_("Размышление модели (OpenAI)"),
        help_text=_(
            "Только для думающих моделей OpenAI (gpt-5*, o1/o3/o4). Токены размышления тоже оплачиваются, "
            "для переписывания заголовков достаточно «Не думать». Для остальных моделей и Groq игнорируется."
        ),
    )

    prompt = models.TextField(
        default=DEFAULT_AUTOPOST_PROMPT,
        verbose_name=_("Промпт"),
        help_text=_("Доступные переменные: {{title}}, {{description}}, {{alt_text}}, {{annotation}}"),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Дата создания"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Дата обновления"))

    class Meta:
        verbose_name = _("Уникализация автопостинга")
        verbose_name_plural = _("Уникализация автопостинга")
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} ({self.get_provider_display()}: {self.model})"


def get_default_autopost_uniqueness_config():
    # Лише id: функцію викликає міграція 0017, коли в БД ще немає колонок з 0018 (provider тощо)
    return (
        AutoPostUniquenessConfig.objects
        .filter(is_active=True)
        .order_by("id")
        .values_list("id", flat=True)
        .first()
    )


def normalize_site_url(site_url: str) -> str:
    """Гарантує, що базовий URL сайту закінчується рівно на один '?'."""
    return (site_url or "").strip().rstrip("?") + "?"


class AutoPostConfig(models.Model):
    task = models.OneToOneField(
        ParseTask,
        on_delete=models.CASCADE,
        related_name="autopost_config",
        verbose_name=_("Задание"),
    )

    webhook_token = models.UUIDField(
        verbose_name=_("Webhook токен"),
        help_text=_("UUID токен из сервиса автопостинга"),
        blank=True,
        null=True,
    )

    board_name = models.CharField(
        max_length=255,
        verbose_name=_("Название доски Pinterest"),
    )

    min_interval = models.PositiveIntegerField(
        default=100,
        verbose_name=_("Минимальный интервал (минуты)"),
        help_text=_("Минимальное время между постами в минутах"),
    )

    max_interval = models.PositiveIntegerField(
        default=200,
        verbose_name=_("Максимальный интервал (минуты)"),
        help_text=_("Максимальное время между постами в минутах"),
    )

    site_url = models.URLField(
        max_length=500,
        verbose_name=_("Базовый URL сайта"),
        help_text=_("Например: https://example.com/?"),
        default="https://example.com/?",
    )

    use_uniqueness = models.BooleanField(
        default=True,
        verbose_name=_("Уникализировать перед постингом"),
    )

    uniqueness_config = models.ForeignKey(
        "AutoPostUniquenessConfig",
        on_delete=models.SET_NULL,
        related_name="autopost_configs",
        null=True,
        blank=True,
        default=get_default_autopost_uniqueness_config,
        verbose_name=_("Конфиг уникализации"),
        help_text=_("Модель, ключ и промпт настраиваются в разделе «Уникализация автопостинга»"),
    )

    status = models.CharField(
        max_length=20,
        choices=AutoPostStatus.choices,
        default=AutoPostStatus.IDLE,
        verbose_name=_("Статус автопостинга"),
    )

    celery_task_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("ID Celery задачи автопостинга"),
    )

    posted_count = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Опубликовано пинов"),
    )

    total_count = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Всего пинов"),
    )

    error_message = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("Сообщение об ошибке"),
    )

    started_at = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name=_("Дата начала постинга"),
    )

    finished_at = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name=_("Дата завершения постинга"),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Дата создания"),
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_("Дата обновления"),
    )

    def clean(self):
        if self.min_interval > self.max_interval:
            raise ValidationError({
                "max_interval": _("Максимальный интервал должен быть не меньше минимального"),
            })

    def save(self, *args, **kwargs):
        if self.site_url:
            self.site_url = normalize_site_url(self.site_url)
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = _("Настройка автопостинга")
        verbose_name_plural = _("Настройки автопостинга")

    def __str__(self):
        return _("Автопостинг для задания #%(id)s") % {"id": self.task.id}


class AutoPostQueue(models.Model):
    """Черга для автопостингу пінів"""

    config = models.ForeignKey(
        AutoPostConfig,
        on_delete=models.CASCADE,
        related_name="queue_items",
        verbose_name=_("Конфигурация автопостинга"),
    )

    pin = models.ForeignKey(
        "results.PinResult",
        on_delete=models.CASCADE,
        related_name="post_queue_items",
        verbose_name=_("Пин"),
    )

    scheduled_at = models.DateTimeField(
        verbose_name=_("Запланировано на"),
        db_index=True,
    )

    status = models.CharField(
        max_length=20,
        choices=PostQueueStatus.choices,
        default=PostQueueStatus.PENDING,
        verbose_name=_("Статус"),
        db_index=True,
    )

    posted_at = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name=_("Опубликовано"),
    )

    error_message = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("Сообщение об ошибке"),
    )

    attempts = models.PositiveSmallIntegerField(
        default=0,
        verbose_name=_("Количество попыток"),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Дата создания"),
    )

    class Meta:
        verbose_name = _("Элемент очереди автопостинга")
        verbose_name_plural = _("Очередь автопостинга")
        ordering = ["scheduled_at"]
        indexes = [
            models.Index(fields=["status", "scheduled_at"]),
            models.Index(fields=["config", "status"]),
        ]

    def __str__(self):
        return _("Пост #%(pin_id)s запланирован на %(time)s") % {
            "pin_id": self.pin.id,
            "time": self.scheduled_at
        }
