"""Rename the manual selection audit reason "current editor" to "past editor" (#3266).

In a manual selection round the editor in charge when the list was calculated is replaced by the selection, whatever
the choice, so the round stores them as a past editor. Rounds recorded with the old wording are rewritten; the reverse
operation restores it.
"""

from django.db import migrations

OLD_REASON = "current editor"
NEW_REASON = "past editor"


def _move(apps, old: str, new: str) -> None:
    """Rewrite the candidates' ``reason`` from ``old`` to ``new``, on manual selection rounds only."""
    AutomaticAssignmentCandidate = apps.get_model("wjs_review", "AutomaticAssignmentCandidate")
    AutomaticAssignmentCandidate.objects.filter(audit__algorithm="manual", reason=old).update(reason=new)


def forwards(apps, schema_editor):
    """Move "current editor" rows to "past editor"."""
    _move(apps, OLD_REASON, NEW_REASON)


def backwards(apps, schema_editor):
    """Move "past editor" rows back to "current editor"."""
    _move(apps, NEW_REASON, OLD_REASON)


class Migration(migrations.Migration):
    dependencies = [
        ("wjs_review", "0027_automaticassignmentaudit_manual_algorithm"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
