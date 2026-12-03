import unittest
from unittest.mock import Mock
from lcu.data.skin_scraper import LCUSkinScraper

class NativeVariantTests(unittest.TestCase):
    def scraper(self,children):
        scraper=LCUSkinScraper(Mock())
        scraper.cache.skins=[{'skinId':103002,'skinName':'暗影妖狐 阿狸','chromaDetails':children}]
        return scraper

    def test_cn_single_unnamed_variant_resolves_actual_archive_id(self):
        result=self.scraper([{'id':103053,'name':''}]).find_skin_by_text('暗影妖狐 阿狸 入梦之影')
        self.assertEqual(result[0],103053)

    def test_known_variant_name(self):
        self.assertEqual(self.scraper([{'id':103053,'name':'入梦之影'},{'id':103054,'name':'其他'}]).find_skin_by_text('暗影妖狐 阿狸 入梦之影')[0],103053)

    def test_does_not_guess_among_unnamed_siblings_or_fall_back_to_parent(self):
        self.assertIsNone(self.scraper([{'id':103053,'name':''},{'id':103054,'name':''}]).find_skin_by_text('暗影妖狐 阿狸 红'))

    def test_parent_selection_stays_parent(self):
        self.assertEqual(self.scraper([{'id':103053,'name':''}]).find_skin_by_text('暗影妖狐 阿狸')[0],103002)

    def test_mismatched_named_variant_is_rejected(self):
        self.assertIsNone(self.scraper([{'id':103053,'name':'入梦之影'}]).find_skin_by_text('暗影妖狐 阿狸 红'))
