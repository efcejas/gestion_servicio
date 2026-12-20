from django.contrib.auth import get_user_model


def profesionales_con_cuenta():
    return get_user_model().objects.filter(
        rol__in=['medico_staff', 'jefe_residentes', 'instructor_residentes',
                 'medico_residente', 'jefe_servicio'],
    ).order_by('last_name', 'first_name', 'username')
