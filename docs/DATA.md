# Loading the district's data

The demo uses sample data made by `python manage.py seed`. To use real data, prepare one CSV file per register (UTF-8, first row = column names) and load it:

```bash
python manage.py import_registers locations  villages.csv
python manage.py import_registers shelters   shelters.csv
python manage.py import_registers resources  boats.csv
python manage.py import_registers vulnerable health_list.csv
python manage.py import_registers posts      posts.csv
```

* Rows are matched on `code`. Loading a corrected file again updates the rows in place.
* Each file loads in one transaction. If one row is bad, nothing changes, and the error names the line.
* Load `locations` first, because the other files refer to place codes.
* Columns in **bold** are required.

## locations

| Column | Example | Notes |
|---|---|---|
| **code** | `51021` | Unique. The sample uses block `5`, panchayat `51`, village `5102`, tola `51021`. |
| **name** | `Bandh tola` | |
| name_hi | `बांध टोला` | |
| **level** | `tola` | `district`, `subdivision`, `block`, `panchayat`, `village` or `tola` |
| parent | `5102` | Code of the place one level up |
| lat, lon | `25.47`, `86.60` | Used for "nearest" suggestions and the map |
| population | `640` | |

## shelters

| Column | Example | Notes |
|---|---|---|
| **code** | `SH-GOG-01` | |
| **name** | `High School, Jamalpur` | |
| name_hi | | |
| **kind** | `relief_camp` | `relief_camp`, `night_shelter` or `health_facility` |
| **location** | `5102` | Place code |
| capacity | `250` | People |
| has_kitchen | `yes` | yes / no |
| accessible | `yes` | Usable by persons with disability |
| hazards | `flood;cold_wave` | Separated by `;` |

## resources

| Column | Example | Notes |
|---|---|---|
| **code** | `BOAT-GOG-03` | |
| **kind** | `motor_boat` | `country_boat`, `motor_boat`, `life_jacket`, `polythene`, `medical_team`, `sdrf_team`, `vehicle`, `water_tanker`, `bonfire_point`, `blanket_stock`, `fire_tender` |
| **name** | `Motor boat 3, Gogri` | |
| quantity | `1` | |
| owner | `government` | `government` or `private` (hired) |
| home_post | `CO-GOGRI` | Post that holds it |
| location | `5102` | Where it is kept |
| operator_name, operator_phone | | Boatman or team lead |
| verified | `yes` | Physically checked before the season |

## vulnerable

Restricted data. Only the control room, health posts in their block, and posts with a task for the person can see it. Every view is logged.

| Column | Example | Notes |
|---|---|---|
| **code** | `VP-0001` | |
| **location** | `51021` | Place code |
| **category** | `pregnant` | `pregnant`, `infant`, `elderly`, `disabled` or `sick` |
| **name** | | |
| age | `24` | |
| note | `EDD 20 July` | At most 140 characters |
| contact | | ASHA or family phone |

## posts

| Column | Example | Notes |
|---|---|---|
| **code** | `CO-GOGRI` | Login name |
| **name** | `Circle Officer, Gogri` | |
| name_hi | | |
| **level** | `circle` | `control_room`, `subdivision`, `block`, `circle`, `department` or `field` |
| **department** | `circle` | `control`, `circle`, `health`, `police`, `sdrf`, `phed`, `rwd`, `building`, `wrd`, `animal`, `icds` or `fire` |
| area | `5` | Place code of the area it covers |
| parent | `SDO-GOGRI` | Next post up the alert chain |
| phone | | |
| holder | | Current officer, for the record |
| pin | `4821` | Required for a new post. If left empty on an update, the PIN stays unchanged. Use `set_pin` to rotate. |
