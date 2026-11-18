"""Use the repair-first policy with the local application's strict cell scope."""

from repair_first import RepairFirstSession
from scoped_repair import ScopedRepairSession


class ApplicationRepairSession(RepairFirstSession):
    def check_candidate(self, formula):
        return ScopedRepairSession.check_candidate(self, formula)
