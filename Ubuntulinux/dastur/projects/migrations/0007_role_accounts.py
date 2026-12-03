from django.db import migrations, models


def name_the_accounts(apps, schema_editor):
    """The one account of an older mode 2 project gets its role's name."""
    project_model = apps.get_model("projects", "Project")
    account_model = apps.get_model("projects", "ProjectAccount")
    for project in project_model.objects.filter(mode="account").exclude(account_role=""):
        account_model.objects.filter(project=project, alias="A").update(label=project.account_role)


class Migration(migrations.Migration):
    dependencies = [("projects", "0006_always_production")]

    operations = [
        migrations.AddField(
            model_name="project",
            name="make_records",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="projectaccount",
            name="label",
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AlterField(
            model_name="project",
            name="mode",
            field=models.CharField(
                choices=[
                    ("admin", "Sayt linki + admin login"),
                    ("account", "Sayt linki + rollarning login va paroli"),
                    ("code", "Kod + sayt linki"),
                    ("code_admin", "Kod + sayt linki + admin login"),
                ],
                default="code",
                max_length=12,
            ),
        ),
        migrations.RunPython(name_the_accounts, migrations.RunPython.noop),
    ]
