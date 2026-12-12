import logging

from django.db import models
from django.utils import timezone

logger = logging.getLogger(__name__)

from django.db import transaction

class SoftDeleteQuerySet(models.QuerySet):
    def delete(self):
        deleted_count = 0
        deleted_by_model = {}

        with transaction.atomic(using=self.db):
            for instance in self.iterator():
                count, details = instance.delete(using=self.db)
                deleted_count += count

                for model, model_count in details.items():
                    deleted_by_model[model] = (
                        deleted_by_model.get(model, 0) + model_count
                    )

        return deleted_count, deleted_by_model

class SoftDeleteManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class AllObjectsManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    pass


class SoftDeleteModel(models.Model):
    extra_data = models.JSONField(default=dict, blank=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        if self.is_deleted:
            return 0, {}

        self.is_deleted = True
        self.deleted_at = timezone.now()
        update_fields = ["is_deleted", "deleted_at"]
        if hasattr(self, "is_active"):
            self.is_active = False
            update_fields.append("is_active")
        self.save(using=using, update_fields=update_fields)
        logger.info("Soft-deleted %s id=%s", self._meta.label, self.pk)
        return 1, {self._meta.label: 1}

    def hard_delete(self, using=None, keep_parents=False):
        return super().delete(using=using, keep_parents=keep_parents)
