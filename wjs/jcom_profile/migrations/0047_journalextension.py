"""Add JournalExtension, additional WJS information about a journal (specs#1099)."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("jcom_profile", "0046_staffkeyword_unique_parameters_keyword"),
        ("journal", "0066_issue_type_bleach_20240507_1359"),
    ]

    operations = [
        migrations.CreateModel(
            name="JournalExtension",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "accepted_papers_digest_last_sent",
                    models.DateTimeField(
                        blank=True,
                        help_text="The next digest lists the papers accepted after this time. Empty: no digest run yet. Move it back to send again the papers accepted since then. Refs wjs/specs#1099.",
                        null=True,
                        verbose_name="Accepted papers digest: end of the period covered by the last digest",
                    ),
                ),
                (
                    "journal",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="wjs_extension",
                        to="journal.journal",
                        verbose_name="Journal",
                    ),
                ),
            ],
            options={
                "verbose_name": "Journal extension",
                "verbose_name_plural": "Journal extensions",
            },
        ),
    ]
