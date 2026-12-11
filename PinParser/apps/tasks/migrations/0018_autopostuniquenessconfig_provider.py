from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tasks', '0017_autopost_uniqueness_config'),
    ]

    operations = [
        migrations.AddField(
            model_name='autopostuniquenessconfig',
            name='provider',
            field=models.CharField(
                choices=[('groq', 'Groq'), ('openai', 'OpenAI (ChatGPT)')],
                default='groq', max_length=20, verbose_name='Провайдер',
            ),
        ),
        migrations.AddField(
            model_name='autopostuniquenessconfig',
            name='reasoning_effort',
            field=models.CharField(
                choices=[
                    ('off', 'Не думать (самый дешёвый)'), ('low', 'Немного (low)'),
                    ('medium', 'Средне (medium)'), ('high', 'Много (high)'),
                    ('default', 'По умолчанию модели'),
                ],
                default='off', max_length=20, verbose_name='Размышление модели (OpenAI)',
                help_text=(
                    'Только для думающих моделей OpenAI (gpt-5*, o1/o3/o4). Токены размышления тоже оплачиваются, '
                    'для переписывания заголовков достаточно «Не думать». Для остальных моделей и Groq игнорируется.'
                ),
            ),
        ),
        migrations.AlterField(
            model_name='autopostuniquenessconfig',
            name='api_key',
            field=models.CharField(help_text='Groq: ключ gsk_..., OpenAI: ключ sk-...', max_length=255, verbose_name='API ключ'),
        ),
        migrations.AlterField(
            model_name='autopostuniquenessconfig',
            name='model',
            field=models.CharField(
                default='qwen/qwen3.6-27b', max_length=100, verbose_name='Модель',
                help_text='Groq: например qwen/qwen3.8-27b, openai/gpt-oss-120b. OpenAI: например gpt-4o-mini, gpt-4.1-mini',
            ),
        ),
    ]
