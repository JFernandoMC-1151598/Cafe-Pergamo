from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fincas', '0019_avance_negociacion'),
    ]

    operations = [
        migrations.CreateModel(
            name='AfiliacionAsociacion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('asociacion_id', models.UUIDField(db_index=True, help_text='ID del usuario con rol ASOCIACION.', verbose_name='Asociación')),
                ('productor_id', models.UUIDField(db_index=True, help_text='ID del usuario con rol PRODUCTOR que pertenece a la asociación.', verbose_name='Productor afiliado')),
                ('activo', models.BooleanField(default=True, help_text='False cuando el productor se retiró; se conserva el historial.', verbose_name='Afiliación vigente')),
                ('creado_en', models.DateTimeField(auto_now_add=True)),
                ('actualizado_en', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'Afiliación a asociación',
                'verbose_name_plural': 'Afiliaciones a asociaciones',
                'db_table': 'fincas_afiliacion_asociacion',
                'managed': True,
                'constraints': [models.UniqueConstraint(fields=('asociacion_id', 'productor_id'), name='uq_afiliacion_asociacion_productor')],
            },
        ),
    ]
