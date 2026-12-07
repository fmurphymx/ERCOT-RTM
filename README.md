# ERCOT RTM — DC_L y DC_R

Histórico horario en USD/MWh de los LMP SCED de ERCOT (NP6-788-CD), siguiendo el promedio aritmético de `getERCOT("RTM", ...)` del código R original. No es el SPP oficial de liquidación. No requiere PostgreSQL.

## GitHub

1. Crear un repositorio privado y subir el contenido de esta carpeta (incluida `.github/workflows/update.yml`). No subir los R originales con credenciales.
2. Renovar la contraseña y la clave de suscripción anteriormente escritas en R.
3. En Settings > Secrets and variables > Actions > New repository secret, crear `ERCOT_USERNAME`, `ERCOT_PASSWORD` y `ERCOT_SUBSCRIPTION_KEY`.
4. En Actions, abrir Update ERCOT RTM y ejecutar Run workflow. Comprobar que el CSV se actualiza. El workflow se ejecuta diariamente a las 08:15 de Ciudad de México en la rama predeterminada. Requiere permiso para escribir en esa rama; las reglas de protección pueden impedir el push.

## Ejecución local

Python 3.12. Instalar `python -m pip install -r requirements.txt`. Definir las tres variables de entorno anteriores en la sesión de forma segura y ejecutar:

```sh
python -m unittest -v
python update_rtm.py
python update_rtm.py --days 1
python update_rtm.py --start 2026-12-01 --end 2026-12-06
```

Por defecto, consulta los últimos siete días completos en Texas y sustituye sus filas en el CSV. Los precios se conservan a dos decimales. La API directa puede limitar su ventana histórica; para fechas antiguas puede requerirse la API de archivos históricos de ERCOT (no implementada). `--days` acepta 1–28, sujeto a disponibilidad de la API.

## Datos y limitaciones

CSV: `Fecha,Hora,DC_L,DC_R`. Fecha y hora local del mercado ERCOT (America/Chicago); Hora es la hora de SCED más uno, como en R. En primavera falta HE03; en otoño se combinan ambas HE02 en un único promedio, siguiendo la agrupación del original. No usar esta representación para liquidación que exija distinguir ambas horas. El programa conserva las observaciones con flag de hora repetida diferente.

Se consulta cada nodo y fecha, se recorren todas las páginas, se valida cobertura de horas y se avisa si hay menos de diez observaciones SCED en una hora. La cobertura horaria no garantiza que cada observación individual esté presente. No se rellena con ceros. Si falla una descarga o falta alguna hora esperada no se cambia el CSV. Las fechas fuera de la ventana se conservan; si el workflow estuvo detenido más de siete días habrá que rellenar manualmente las fechas faltantes. El histórico inicial está vacío, no contiene datos inventados. Para importar CSV antiguos DAM/RTM se necesitaría una migración adicional.

Pruebas unitarias con datos simulados: campos, horario de verano, promedio, paginación, actualización y conservación ante errores. No se ha probado contra la API real con credenciales de la cuenta.

Documentación: https://developer.ercot.com/applications/pubapi/user-guide/registration-and-authentication/ y https://www.ercot.com/mp/data-products/data-product-details?id=NP6-788-CD
