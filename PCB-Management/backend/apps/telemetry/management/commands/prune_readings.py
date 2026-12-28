from django.core.management.base import BaseCommand

from apps.telemetry.retention import prune_old_readings


class Command(BaseCommand):
    help = "删除超过保留天数的传感器历史记录（上报时也会自动清理）。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="保留最近多少天的数据，默认读取 PCB_READING_RETENTION_DAYS（7 天）。",
        )

    def handle(self, *args, **options):
        days = options["days"]
        deleted = prune_old_readings(days=days)
        self.stdout.write(
            self.style.SUCCESS(f"已清理 {deleted} 条过期传感器记录。")
        )
