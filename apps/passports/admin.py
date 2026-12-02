from django.contrib import admin, messages
from django.db.models import Q
from django.utils.timezone import now
from .models import Passport
from .services import render_passport_pdf
from django.contrib.admin import SimpleListFilter


class ImportedFilter(SimpleListFilter):
    title = "Тип паспорта"
    parameter_name = "imported"

    def lookups(self, request, model_admin):
        return (
            ("1", "Старые (импорт)"),
            ("0", "Новые"),
        )

    def queryset(self, request, qs):
        if self.value() == "1":
            return qs.filter(old_passport_number__isnull=False).exclude(old_passport_number__exact="")
        if self.value() == "0":
            return qs.filter(Q(old_passport_number__isnull=True) | Q(old_passport_number__exact=""))
        return qs

@admin.register(Passport)
class PassportAdmin(admin.ModelAdmin):
    list_display = ("number", "old_passport_number", "horse", "status", "version", "imported_badge", "active_badge", "issue_date", "created_at")
    list_filter = ("status", "issue_date", "version", ImportedFilter)
    search_fields = ("number", "old_passport_number", "horse__name", "horse__registry_no", "horse__microchip")
    readonly_fields = (
        "barcode_value",
        "number", "qr_public_id", "created_at",
        "barcode_image", "qr_image", "pdf_file",
        "version", "public_link",
    )

    fieldsets = (
        ("Паспорт", {
            "classes": ("tab", "tab-main"),
            "fields": ("number", "old_passport_number", "horse", "status", "version", "issue_date"),
        }),
        ("Коды", {
            "classes": ("tab", "tab-codes"),
            "fields": ("barcode_value", "barcode_image", "qr_public_id", "qr_image", "public_link"),
            "description": "Штрих-код и QR генерируются автоматически при выпуске.",
        }),
        ("Файл", {
            "classes": ("tab", "tab-file"),
            "fields": ("pdf_file",),
        }),
        ("Аннулирование / Служебное", {
            "classes": ("tab", "tab-service"),
            "fields": ("revoked_reason", "created_at"),
        }),
    )

    def imported_badge(self, obj):
        return "Старый (импорт)" if obj.has_old else "Новый"

    imported_badge.short_description = "Тип"

    def active_badge(self, obj):
        return "Действующий" if obj.is_active else "Неактивен"

    active_badge.short_description = "Состояние"

    def public_link(self, obj):
        return obj.public_url if obj and obj.number else ""

    public_link.short_description = "Публичная ссылка"

    actions = ["issue_passport", "revoke_passport", "reissue_passport", "refresh_passport_pdf"]

    @admin.action(description="Выпустить паспорт (генерировать штрих/QR и PDF)")
    def issue_passport(self, request, queryset):
        ok = 0
        for p in queryset:
            if p.status != Passport.Status.DRAFT:
                continue
            p.barcode_value = p.barcode_value or p.horse.microchip or p.horse.registry_no
            p.generate_codes()
            render_passport_pdf(p)
            p.status = Passport.Status.ISSUED
            p.issue_date = p.issue_date or now().date()
            p.save()
            ok += 1
        messages.success(request, f"Выпущено: {ok}")

    @admin.action(description="Аннулировать паспорт")
    def revoke_passport(self, request, queryset):
        cnt = queryset.update(status=Passport.Status.REVOKED)
        messages.warning(request, f"Аннулировано: {cnt}")

    @admin.action(description="Переоформить (версию +1, статус Переоформлен)")
    def reissue_passport(self, request, queryset):
        ok = 0
        for p in queryset:
            p.version += 1
            p.status = Passport.Status.REISSUED
            p.generate_codes()
            render_passport_pdf(p)
            p.issue_date = now().date()
            p.save()
            ok += 1
        messages.success(request, f"Переоформлено: {ok}")

    @admin.action(description="Обновить PDF без переоформления", permissions=["change"])
    def refresh_passport_pdf(self, request, queryset):
        active = queryset.filter(status__in=(Passport.Status.ISSUED, Passport.Status.REISSUED))
        updated = 0
        for passport in active:
            previous_pdf = passport.pdf_file.name
            render_passport_pdf(passport)
            # Если паспорт параллельно переоформили, сохраняем PDF от переоформления.
            updated += active.filter(
                pk=passport.pk,
                status=passport.status,
                version=passport.version,
                issue_date=passport.issue_date,
                pdf_file=previous_pdf,
            ).update(pdf_file=passport.pdf_file.name)

        if updated:
            messages.success(request, f"PDF обновлено: {updated}")
        else:
            messages.warning(request, "PDF не обновлены. Убедитесь, что выбран действующий паспорт.")
