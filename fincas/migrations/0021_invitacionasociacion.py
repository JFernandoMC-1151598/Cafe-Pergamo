from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fincas', '0020_afiliacionasociacion'),
    ]

    operations = [
        migrations.CreateModel(
            name='InvitacionAsociacion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('asociacion_id', models.UUIDField(db_index=True, verbose_name='Asociación que invita')),
                ('productor_id', models.UUIDField(db_index=True, verbose_name='Productor invitado')),
                ('correo_productor', models.EmailField(max_length=254, verbose_name='Correo al que se envió la invitación')),
                ('estado', models.CharField(choices=[('PENDIENTE', 'Pendiente'), ('ACEPTADA', 'Aceptada'), ('RECHAZADA', 'Rechazada'), ('CANCELADA', 'Cancelada'), ('EXPIRADA', 'Expirada')], default='PENDIENTE', max_length=10)),
                ('token', models.CharField(help_text='Identificador aleatorio que va en el enlace del correo; aceptar exige además iniciar sesión.', max_length=64, unique=True)),
                ('creado_en', models.DateTimeField(auto_now_add=True)),
                ('vence_en', models.DateTimeField()),
                ('respondido_en', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'verbose_name': 'Invitación a asociación',
                'verbose_name_plural': 'Invitaciones a asociaciones',
                'db_table': 'fincas_invitacion_asociacion',
                'ordering': ['-creado_en'],
                'managed': True,
                'constraints': [models.UniqueConstraint(condition=models.Q(('estado', 'PENDIENTE')), fields=('asociacion_id', 'productor_id'), name='uq_invitacion_pendiente_por_par')],
            },
        ),
    ]
