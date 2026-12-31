"""
Formularios para gestión operativa de consultorios.
"""

from datetime import datetime

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from .models import (
    BloqueHorario,
    Consultorio,
    DiaSemana,
    EstadoBloque,
    MotivoAusencia,
    ProfesionalExterno,
    SolicitudAgendaExtra,
    TipoActividad,
    TipoTitularBloque,
    FrecuenciaBloque,
)
from .utils import ConflictDetector
from .selectors import profesionales_con_cuenta

User = get_user_model()


CLASE_CONTROL_CONSULTORIOS = (
    'consultorios-form-control w-full rounded border border-gray-300 bg-white text-gray-900 '
    'px-3 py-2 focus:border-blue-500 focus:ring-blue-500'
)


def _fecha_busqueda(label, *, required=True):
    return forms.DateField(
        label=label, required=required, input_formats=('%Y-%m-%d', '%d/%m/%Y'),
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date', 'lang': 'es-AR'}),
        error_messages={'invalid': 'Ingresá una fecha válida en formato día/mes/año.'},
    )


class BuscarDisponibilidadForm(forms.Form):
    dia_semana = forms.TypedChoiceField(label='Día de la semana', choices=DiaSemana.choices, coerce=int)
    hora_inicio = forms.TimeField(label='Desde las', widget=forms.TimeInput(
        format='%H:%M', attrs={'type': 'time', 'lang': 'es-AR'}))
    hora_fin = forms.TimeField(label='Hasta las', widget=forms.TimeInput(
        format='%H:%M', attrs={'type': 'time', 'lang': 'es-AR'}))
    frecuencia = forms.ChoiceField(label='Frecuencia', choices=FrecuenciaBloque.choices)
    fecha_inicio_vigencia = _fecha_busqueda('Fecha de inicio')
    fecha_fin_vigencia = _fecha_busqueda('Fecha de fin (opcional)', required=False)
    fecha_referencia_recurrencia = _fecha_busqueda('Primer día de la quincena', required=False)

    def __init__(self, data=None, *args, **kwargs):
        if data is not None:
            data = data.copy()
            for nombre in ('fecha_inicio_vigencia', 'fecha_fin_vigencia', 'fecha_referencia_recurrencia'):
                valor = data.get(nombre)
                if isinstance(valor, str) and '/' in valor:
                    try:
                        data[nombre] = datetime.strptime(valor, '%d/%m/%Y').date().isoformat()
                    except ValueError:
                        pass
        super().__init__(data, *args, **kwargs)
        for campo in self.fields.values():
            campo.widget.attrs['class'] = CLASE_CONTROL_CONSULTORIOS

    def clean(self):
        datos = super().clean()
        inicio = datos.get('hora_inicio')
        fin = datos.get('hora_fin')
        desde = datos.get('fecha_inicio_vigencia')
        hasta = datos.get('fecha_fin_vigencia')
        referencia = datos.get('fecha_referencia_recurrencia')
        dia = datos.get('dia_semana')

        if inicio and fin and inicio >= fin:
            self.add_error('hora_fin', 'La hora de fin debe ser posterior al inicio.')
        if desde and hasta and hasta < desde:
            self.add_error('fecha_fin_vigencia', 'El fin de vigencia no puede ser anterior al inicio.')
        if datos.get('frecuencia') == FrecuenciaBloque.QUINCENAL:
            if not referencia:
                self.add_error('fecha_referencia_recurrencia', 'Indicá la fecha de referencia quincenal.')
            elif dia is not None and referencia.weekday() != dia:
                self.add_error('fecha_referencia_recurrencia', 'La referencia debe coincidir con el día elegido.')
            elif (desde and referencia < desde) or (hasta and referencia > hasta):
                self.add_error('fecha_referencia_recurrencia', 'La referencia debe estar dentro de la vigencia.')
        return datos


class BloqueHorarioForm(forms.ModelForm):
    """Formulario principal para alta/edición de bloques horarios."""

    class Meta:
        model = BloqueHorario
        fields = [
            'consultorio',
            'tipo_titular',
            'profesional_asignado_temporal',
            'profesional_interno',
            'profesional_externo',
            'equipo',
            'dia_semana',
            'hora_inicio',
            'hora_fin',
            'fecha_inicio_vigencia',
            'fecha_fin_vigencia',
            'frecuencia',
            'fecha_referencia_recurrencia',
            'tipo_actividad',
            'tipo_lista',
            'permite_cobertura_residente',
            'prioridad_cobertura',
            'competencia_requerida',
            'estado',
            'observaciones',
        ]
        widgets = {
            'hora_inicio': forms.TimeInput(attrs={'type': 'time'}),
            'hora_fin': forms.TimeInput(attrs={'type': 'time'}),
            'fecha_inicio_vigencia': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
            'fecha_fin_vigencia': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
            'fecha_referencia_recurrencia': forms.DateInput(
                format='%Y-%m-%d',
                attrs={'type': 'date'},
            ),
            'observaciones': forms.Textarea(attrs={'rows': 3}),
            'competencia_requerida': forms.TextInput(attrs={'placeholder': 'Ej: Puncion mamaria, Elastografia'}),
        }

    def __init__(self, *args, solo_planta=False, **kwargs):
        super().__init__(*args, **kwargs)
        base_class = (
            'consultorios-form-control w-full rounded border border-gray-300 '
            'bg-white text-gray-900 px-3 py-2 focus:border-blue-500 '
            'focus:outline-none focus:ring-1 focus:ring-blue-500'
        )
        for field_name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', 'h-4 w-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500')
            else:
                field.widget.attrs.setdefault('class', base_class)
                if isinstance(field.widget, (forms.TimeInput, forms.DateInput)):
                    style = field.widget.attrs.get('style', '')
                    if 'color-scheme' not in style:
                        field.widget.attrs['style'] = (style + '; color-scheme: light;').strip('; ')

        self.fields['profesional_interno'].queryset = User.objects.filter(
            is_active=True,
            rol__in=[
                'medico_staff',
                'jefe_residentes',
                'instructor_residentes',
                'medico_residente',
                'jefe_servicio',
            ]
        ).order_by('last_name', 'first_name', 'username')

        self.fields['profesional_asignado_temporal'].queryset = User.objects.filter(
            is_active=True,
            rol__in=['medico_residente', 'jefe_residentes', 'instructor_residentes']
        ).order_by('last_name', 'first_name', 'username')
        if solo_planta:
            self.fields['tipo_titular'].choices = [(TipoTitularBloque.NOMINAL, 'Nominal (profesional fijo)')]
            self.fields['profesional_interno'].queryset = self.fields['profesional_interno'].queryset.filter(
                rol__in=('medico_staff', 'jefe_servicio'),
            )
            self.fields['profesional_asignado_temporal'].queryset = User.objects.none()
            self.fields['tipo_lista'].choices = [
                opcion for opcion in self.fields['tipo_lista'].choices if opcion[0] != 'LISTA_POOL'
            ]
        self.fields['profesional_asignado_temporal'].required = False
        for nombre_campo in ('profesional_interno', 'profesional_asignado_temporal'):
            self.fields[nombre_campo].label_from_instance = (
                lambda profesional: profesional.get_full_name().strip() or profesional.get_username()
            )

        # Asegura que el navegador muestre las fechas guardadas en edición.
        if self.instance and self.instance.pk:
            if self.instance.fecha_inicio_vigencia:
                self.initial['fecha_inicio_vigencia'] = self.instance.fecha_inicio_vigencia.strftime('%Y-%m-%d')
            if self.instance.fecha_fin_vigencia:
                self.initial['fecha_fin_vigencia'] = self.instance.fecha_fin_vigencia.strftime('%Y-%m-%d')
            if self.instance.fecha_referencia_recurrencia:
                self.initial['fecha_referencia_recurrencia'] = (
                    self.instance.fecha_referencia_recurrencia.strftime('%Y-%m-%d')
                )

        if not self.instance.pk and 'fecha_referencia_recurrencia' not in self.initial:
            self.initial['fecha_referencia_recurrencia'] = self.initial.get(
                'fecha_inicio_vigencia'
            )

    def clean(self):
        cleaned_data = super().clean()

        consultorio = cleaned_data.get('consultorio')
        tipo_titular = cleaned_data.get('tipo_titular')
        profesional_asignado_temporal = cleaned_data.get('profesional_asignado_temporal')
        profesional_interno = cleaned_data.get('profesional_interno')
        profesional_externo = cleaned_data.get('profesional_externo')
        dia_semana = cleaned_data.get('dia_semana')
        hora_inicio = cleaned_data.get('hora_inicio')
        hora_fin = cleaned_data.get('hora_fin')
        frecuencia = cleaned_data.get('frecuencia')
        fecha_referencia_recurrencia = cleaned_data.get('fecha_referencia_recurrencia')

        if frecuencia == FrecuenciaBloque.QUINCENAL:
            if not fecha_referencia_recurrencia:
                self.add_error(
                    'fecha_referencia_recurrencia',
                    'Indicá la próxima fecha del bloque como referencia.',
                )
            elif dia_semana is not None and fecha_referencia_recurrencia.weekday() != dia_semana:
                self.add_error(
                    'fecha_referencia_recurrencia',
                    'La fecha debe coincidir con el día de semana seleccionado.',
                )
            else:
                inicio_vigencia = cleaned_data.get('fecha_inicio_vigencia')
                fin_vigencia = cleaned_data.get('fecha_fin_vigencia')
                if inicio_vigencia and fecha_referencia_recurrencia < inicio_vigencia:
                    self.add_error(
                        'fecha_referencia_recurrencia',
                        'No puede ser anterior al inicio de vigencia.',
                    )
                if fin_vigencia and fecha_referencia_recurrencia > fin_vigencia:
                    self.add_error(
                        'fecha_referencia_recurrencia',
                        'Debe estar dentro de la vigencia.',
                    )

        if tipo_titular == TipoTitularBloque.NOMINAL:
            if not profesional_interno and not profesional_externo:
                raise ValidationError('Para titular nominal debe seleccionar profesional interno o externo.')
            if profesional_interno and profesional_externo:
                raise ValidationError('Especificar un profesional: interno O externo, no ambos.')
        else:
            if profesional_interno or profesional_externo:
                raise ValidationError(
                    'En bloques genéricos no completar profesional interno/externo. Use solo Nombre asignado (opcional).'
                )

            if profesional_asignado_temporal:
                rol_asignado = getattr(profesional_asignado_temporal, 'rol', None)
                if tipo_titular in (
                    TipoTitularBloque.RESIDENTE_GENERICO,
                    TipoTitularBloque.RESIDENTE_R1,
                    TipoTitularBloque.RESIDENTE_R2,
                    TipoTitularBloque.RESIDENTE_R3,
                    TipoTitularBloque.RESIDENTE_R4,
                ):
                    if rol_asignado != 'medico_residente':
                        raise ValidationError('Para bloques R1-R4, el nombre asignado debe ser un médico residente.')
                if tipo_titular == TipoTitularBloque.JEFES_RESIDENTES:
                    if rol_asignado not in {'jefe_residentes', 'instructor_residentes'}:
                        raise ValidationError('Para jefes, el nombre asignado debe ser jefe de residentes o instructor de residentes.')

        # Los bloques activos se validan en BloqueHorario.clean(), que Django
        # también ejecuta al validar este ModelForm.
        if cleaned_data.get('estado') not in (EstadoBloque.PAUSADO, EstadoBloque.FINALIZADO):
            return cleaned_data

        if not all([consultorio, dia_semana is not None, hora_inicio, hora_fin]):
            return cleaned_data

        conflictos = ConflictDetector.verificar_conflictos(
            consultorio=consultorio,
            profesional_interno=profesional_interno,
            profesional_externo=profesional_externo,
            dia_semana=dia_semana,
            hora_inicio=hora_inicio,
            hora_fin=hora_fin,
            excluir_id=self.instance.id if self.instance and self.instance.id else None,
            fecha_inicio_vigencia=cleaned_data.get('fecha_inicio_vigencia'),
            fecha_fin_vigencia=cleaned_data.get('fecha_fin_vigencia'),
            frecuencia=frecuencia,
            fecha_referencia_recurrencia=fecha_referencia_recurrencia,
        )

        if conflictos['tiene_conflictos']:
            raise ValidationError(conflictos['mensajes'])

        return cleaned_data


class MigracionAgendaForm(forms.Form):
    """Formulario para evaluar migración de una agenda a otro destino."""

    consultorio_destino = forms.ModelChoiceField(
        label='Consultorio destino',
        queryset=Consultorio.objects.none(),
    )
    fecha_destino = forms.DateField(
        label='Fecha destino',
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
    )
    hora_inicio_destino = forms.TimeField(
        label='Hora inicio destino',
        widget=forms.TimeInput(attrs={'type': 'time'}),
    )
    hora_fin_destino = forms.TimeField(
        label='Hora fin destino',
        widget=forms.TimeInput(attrs={'type': 'time'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['consultorio_destino'].queryset = Consultorio.objects.activos().order_by('nombre')

        for field in self.fields.values():
            field.widget.attrs.setdefault('class', _FIELD_CLASS)
            if isinstance(field.widget, (forms.TimeInput, forms.DateInput)):
                style = field.widget.attrs.get('style', '')
                if 'color-scheme' not in style:
                    field.widget.attrs['style'] = (style + '; color-scheme: light;').strip('; ')

    def clean(self):
        cleaned_data = super().clean()
        hora_inicio = cleaned_data.get('hora_inicio_destino')
        hora_fin = cleaned_data.get('hora_fin_destino')
        if hora_inicio and hora_fin and hora_fin <= hora_inicio:
            self.add_error('hora_fin_destino', 'La hora de fin debe ser posterior a la hora de inicio.')
        return cleaned_data



class AusenciaCoberturaForm(forms.Form):
    """
    Formulario para reportar la ausencia de un profesional en un bloque horario.
    El profesional ausente se infiere del bloque; aquí solo se captura la fecha y el motivo.
    """

    _input_class = (
        'consultorios-form-control w-full rounded border border-gray-300 bg-white text-gray-900 px-3 py-2 '
        'focus:border-orange-500 focus:outline-none focus:ring-1 focus:ring-orange-500'
    )

    fecha_ausencia = forms.DateField(
        label='Fecha de inicio',
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
        help_text='Para una ausencia puntual, dejá la fecha de fin vacía.',
    )

    fecha_fin_ausencia = forms.DateField(
        label='Fecha de fin (opcional)',
        required=False,
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
        help_text='Solo si la ausencia dura varios días (ej: vacaciones). El sistema toma solo las fechas vigentes de la agenda del profesional en el rango.',
    )

    motivo = forms.ChoiceField(
        label='Motivo',
        choices=MotivoAusencia.choices,
    )

    detalle_motivo = forms.CharField(
        label='Detalle (opcional)',
        required=False,
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'Información adicional sobre la ausencia...'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', self._input_class)
            if isinstance(field.widget, (forms.TimeInput, forms.DateInput)):
                style = field.widget.attrs.get('style', '')
                if 'color-scheme' not in style:
                    field.widget.attrs['style'] = (style + '; color-scheme: light;').strip('; ')

    def clean(self):
        cleaned_data = super().clean()
        fecha_inicio = cleaned_data.get('fecha_ausencia')
        fecha_fin = cleaned_data.get('fecha_fin_ausencia')
        if fecha_inicio and fecha_fin:
            if fecha_fin < fecha_inicio:
                self.add_error('fecha_fin_ausencia', 'La fecha de fin no puede ser anterior a la fecha de inicio.')
            elif (fecha_fin - fecha_inicio).days > 366:
                self.add_error('fecha_fin_ausencia', 'Usá un rango de hasta 366 días.')
        return cleaned_data


class AusenciaProfesionalForm(AusenciaCoberturaForm):
    profesional = forms.ChoiceField(label='Profesional')

    @staticmethod
    def internos_elegibles():
        return profesionales_con_cuenta().filter(is_active=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        internos = self.internos_elegibles()
        externos = ProfesionalExterno.objects.filter(esta_activo=True).order_by('apellido', 'nombre')
        self.fields['profesional'].choices = (
            [('', 'Seleccioná un profesional')]
            + [(f'interno:{u.pk}', f'{u.get_full_name() or u.username} (interno)') for u in internos]
            + [(f'externo:{p.pk}', f'{p.nombre_completo()} (externo)') for p in externos]
        )
        self.fields['motivo'].choices = [('', 'Seleccioná un motivo')] + list(MotivoAusencia.choices)
        self.order_fields(['profesional', 'fecha_ausencia', 'fecha_fin_ausencia', 'motivo', 'detalle_motivo'])
        self.fields['fecha_ausencia'].help_text = 'Si es un solo día, dejá la fecha de fin vacía.'
        self.fields['fecha_fin_ausencia'].help_text = 'Se revisan todas las agendas del profesional en el período.'


# ---------------------------------------------------------------------------
# Formularios de gestión de salas y profesionales
# ---------------------------------------------------------------------------

class FiltroProfesionalesForm(forms.Form):
    q = forms.CharField(label='Buscar por nombre', required=False, max_length=100)
    activos = forms.ChoiceField(
        label='Estado',
        choices=[('1', 'Solo activos'), ('0', 'Todos')],
    )


_FIELD_CLASS = (
    'consultorios-form-control w-full rounded border border-gray-300 bg-white text-gray-900 px-3 py-2 text-sm '
    'focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500'
)
_CHECKBOX_CLASS = 'h-4 w-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500'


class ConsultorioForm(forms.ModelForm):
    """Alta y edición de salas/consultorios."""

    class Meta:
        model = Consultorio
        fields = ['nombre', 'ubicacion', 'esta_activo', 'observaciones']
        widgets = {
            'observaciones': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', _CHECKBOX_CLASS)
            else:
                field.widget.attrs.setdefault('class', _FIELD_CLASS)
                if isinstance(field.widget, (forms.TimeInput, forms.DateInput)):
                    style = field.widget.attrs.get('style', '')
                    if 'color-scheme' not in style:
                        field.widget.attrs['style'] = (style + '; color-scheme: light;').strip('; ')
                if isinstance(field.widget, (forms.TimeInput, forms.DateInput)):
                    style = field.widget.attrs.get('style', '')
                    if 'color-scheme' not in style:
                        field.widget.attrs['style'] = (style + '; color-scheme: light;').strip('; ')


class ProfesionalExternoForm(forms.ModelForm):
    """Alta y edición de profesionales externos."""

    class Meta:
        model = ProfesionalExterno
        fields = [
            'nombre', 'apellido', 'matricula', 'especialidad',
            'categoria', 'telefono', 'email', 'esta_activo', 'observaciones',
        ]
        widgets = {
            'observaciones': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', _CHECKBOX_CLASS)
            else:
                field.widget.attrs.setdefault('class', _FIELD_CLASS)
                if isinstance(field.widget, (forms.TimeInput, forms.DateInput)):
                    style = field.widget.attrs.get('style', '')
                    if 'color-scheme' not in style:
                        field.widget.attrs['style'] = (style + '; color-scheme: light;').strip('; ')


class SolicitudAgendaExtraForm(forms.ModelForm):
    """Formulario para solicitar una agenda extra fuera del horario habitual."""

    class Meta:
        model = SolicitudAgendaExtra
        fields = [
            'consultorio',
            'profesional_interno',
            'profesional_externo',
            'fecha_solicitada',
            'hora_inicio',
            'hora_fin',
            'tipo_actividad',
            'motivo',
        ]
        widgets = {
            'fecha_solicitada': forms.DateInput(attrs={'type': 'date'}),
            'hora_inicio': forms.TimeInput(attrs={'type': 'time'}),
            'hora_fin': forms.TimeInput(attrs={'type': 'time'}),
            'motivo': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

        self.fields['consultorio'].queryset = Consultorio.objects.activos()
        self.fields['profesional_externo'].queryset = ProfesionalExterno.objects.activos()
        self.fields['profesional_externo'].required = False
        self.fields['profesional_interno'].required = False
        self.fields['profesional_interno'].label_from_instance = (
            lambda profesional: profesional.get_full_name().strip() or profesional.get_username()
        )

        for name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', _CHECKBOX_CLASS)
            else:
                field.widget.attrs.setdefault('class', _FIELD_CLASS)

    def clean(self):
        cleaned_data = super().clean()
        interno = cleaned_data.get('profesional_interno')
        externo = cleaned_data.get('profesional_externo')

        if interno and externo:
            raise ValidationError('Especificar un profesional: interno O externo, no ambos.')

        hora_inicio = cleaned_data.get('hora_inicio')
        hora_fin = cleaned_data.get('hora_fin')
        if hora_inicio and hora_fin and hora_inicio >= hora_fin:
            raise ValidationError({'hora_fin': 'La hora de fin debe ser posterior a la hora de inicio.'})

        return cleaned_data
