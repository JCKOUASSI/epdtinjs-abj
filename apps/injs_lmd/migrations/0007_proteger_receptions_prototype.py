"""Lier les déclarations expérimentales aux événements encore présents.

Une déclaration orpheline bloque la migration ; rien n'est supprimé ni réparé.
Cela ne protège pas les événements pour lesquels aucune déclaration n'existe.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Exists, OuterRef


def refuser_declarations_orphelines(apps, schema_editor):
    Reception = apps.get_model("injs_lmd", "ReceptionOutboxPrototype")
    Evenement = apps.get_model("injs_lmd", "SyncOutboxEvent")
    alias = schema_editor.connection.alias
    evenement_existant = Evenement.objects.using(alias).filter(event_uuid=OuterRef("evenement_uuid"))
    orphelines = (
        Reception.objects.using(alias)
        .annotate(evenement_existant=Exists(evenement_existant))
        .filter(evenement_existant=False)
        .exists()
    )
    if orphelines:
        raise RuntimeError("Migration du prototype refusée : des déclarations sans événement existent.")


class Migration(migrations.Migration):
    dependencies = [
        ("injs_lmd", "0006_outbox_consommateurs_prototype"),
    ]

    operations = [
        migrations.RunPython(refuser_declarations_orphelines, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name="receptionoutboxprototype", name="uniq_outbox_proto_reception"),
        migrations.RenameField(model_name="receptionoutboxprototype", old_name="evenement_uuid", new_name="evenement"),
        migrations.AlterField(
            model_name="receptionoutboxprototype",
            name="evenement",
            field=models.ForeignKey(
                db_column="evenement_uuid",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="receptions_prototype",
                to="injs_lmd.syncoutboxevent",
                to_field="event_uuid",
            ),
        ),
        migrations.AddConstraint(
            model_name="receptionoutboxprototype",
            constraint=models.UniqueConstraint(
                fields=("consommateur", "evenement"), name="uniq_outbox_proto_reception"
            ),
        ),
    ]
