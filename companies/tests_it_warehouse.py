from django.test import TestCase
from companies.models import Company, Location


class ItWarehouseTypeTests(TestCase):
    def setUp(self):
        self.c = Company.objects.create(name='WH Co', code='WHCO')

    def _loc(self, t, zone='Z1', rack='R1', shelf='S1'):
        return Location.objects.create(company=self.c, name='L', location_type=t,
                                       zone=zone, rack=rack, shelf=shelf)

    def test_it_warehouse_is_slot_bearing(self):
        loc = self._loc(Location.LocationType.IT_WAREHOUSE)
        self.assertTrue(loc.is_warehouse())
        self.assertEqual(loc.expanded_zones(), ['Z1'])
        self.assertEqual(loc.get_slot_count(), 1)

    def test_legacy_warehouse_loses_slots(self):
        loc = self._loc(Location.LocationType.WAREHOUSE)
        self.assertFalse(loc.is_warehouse())
        self.assertEqual(loc.get_slot_count(), 0)
        # save() nulls physical slot fields for non-IT-warehouse types
        self.assertIsNone(loc.zone)
        self.assertIsNone(loc.rack)
        self.assertIsNone(loc.shelf)
