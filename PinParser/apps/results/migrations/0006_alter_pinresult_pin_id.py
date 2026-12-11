from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('results', '0004_alter_pinresult_options_alter_pinresult_alt_text_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='pinresult',
            name='pin_id',
            field=models.CharField(blank=True, db_index=True, max_length=255, null=True, verbose_name='ID пина'),
        ),
    ]
