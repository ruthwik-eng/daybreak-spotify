import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import alarm
import play_friday_devotional as player
import scheduler


class AlarmTests(unittest.TestCase):
    def setUp(self):
        self.plan = scheduler.default_schedule(player.PLAYLISTS_BY_DAY)
        self.plan["days"]["friday"]["time"] = "04:00"
        self.now = datetime(2026, 12, 11, 4)
        self.laptop = dict(name="MyLaptop", type="Computer", id="pc", is_active=False)
        self.tv = dict(name="Other", type="TV", id="tv", is_active=True)
        self.sp = Mock()
        self.sp.devices.return_value = {"devices": [self.tv, self.laptop]}
        self.sp.current_playback.return_value = {"device": self.laptop, "is_playing": True,
                                                  "item": {"uri": "spotify:track:a"}}
        self.sp.queue.return_value = {}
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, COMPUTERNAME="MYLAPTOP"))
        self.enterContext(patch.object(alarm, "STATE", Path(self.temp)))
        self.enterContext(patch.object(alarm, "datetime")).now.return_value = self.now
        self.read = self.enterContext(patch.object(alarm, "read_settings", return_value=(True, self.plan)))
        self.prepare = self.enterContext(patch.object(alarm, "prepare", return_value=(
            self.sp, self.laptop, ["spotify:track:a"])))
        self.enterContext(patch.object(alarm, "notify"))
        self.enterContext(patch.object(alarm, "output_status", return_value="signal"))
        self.sound = self.enterContext(patch.object(alarm, "sound_alarm"))
        self.enterContext(patch.object(player.time, "sleep"))

    def test_defaults_and_time_window(self):
        scheduler.validate_schedule(self.plan)
        self.assertEqual(scheduler.due_alarm(self.plan, self.now.replace(hour=3, minute=58)),
                         (self.now, "friday"))
        self.assertIsNone(scheduler.due_alarm(self.plan, self.now.replace(minute=5)))
        self.plan["days"]["friday"]["time"] = "00:01"
        self.assertEqual(scheduler.due_alarm(self.plan, datetime(2026, 12, 10, 23, 59))[1], "friday")
        self.plan["days"]["friday"]["enabled"] = False
        self.assertIsNone(scheduler.due_alarm(self.plan, datetime(2026, 12, 10, 23, 59)))

    @patch.object(player, "library_client")
    def test_liked_songs_use_separate_grant_and_page(self, library):
        self.plan["days"]["friday"]["playlist"] = scheduler.LIKED_SONGS
        scheduler.validate_schedule(self.plan)
        library.return_value = None
        with self.assertRaisesRegex(player.PlaybackError, "Connect"):
            player._fetch_track_uris(self.sp, scheduler.LIKED_SONGS)
        reader = library.return_value = Mock()
        reader.current_user_saved_tracks.side_effect = [
            {"items":[None, {"track":{"type":"track","uri":"spotify:track:1"}}],"next":"more"},
            {"items":[{"track":{"type":"track","uri":"spotify:track:2"}}]}]
        self.assertEqual(player._fetch_track_uris(self.sp, scheduler.LIKED_SONGS),
                         ["spotify:track:1","spotify:track:2"])
        reader.current_user_saved_tracks.assert_called_with(limit=50, offset=2)
        self.sp.playlist_items.assert_not_called()

    def test_invalid_plan(self):
        for key, value in (("time","25:00"), ("enabled",1), ("playlist","spotify:track:x")):
            with self.subTest(key=key), patch.dict(self.plan["days"]["sunday"], {key:value}):
                with self.assertRaises(ValueError):
                    scheduler.validate_schedule(self.plan)

    def test_laptop_only_and_retry(self):
        for _ in range(2):
            self.assertEqual(alarm.run_scheduled(player), 0)
        self.sp.start_playback.assert_called_once_with(device_id="pc", uris=["spotify:track:a"],
                                                       offset={"position":0}, position_ms=0)
        self.sp.volume.assert_called_once_with(100, device_id="pc")
        self.sound.assert_not_called()

    def test_tv_never_used(self):
        self.sp.devices.return_value = {"devices": [self.tv]}
        alarm.run_scheduled(player)
        self.sp.start_playback.assert_not_called()
        self.sp.volume.assert_not_called()
        self.sound.assert_called_once()

    def test_disabled_while_preparing(self):
        self.read.side_effect = [(True,self.plan), (True,self.plan), (False,None)]
        alarm.run_scheduled(player)
        self.sp.start_playback.assert_not_called()
        self.sp.volume.assert_not_called()
        self.sound.assert_not_called()

    def test_no_guesses_during_outage(self):
        self.read.side_effect = alarm.FirebaseControlError("no connection")
        self.assertEqual(alarm.run_scheduled(player), 1)
        self.prepare.assert_not_called()
        self.sound.assert_not_called()

    def test_backup_failure_does_not_replay(self):
        self.prepare.side_effect = player.AuthenticationError("revoked")
        self.sound.side_effect = OSError()
        self.assertEqual(alarm.run_scheduled(player), 1)
        self.assertEqual(alarm.run_scheduled(player), 0)
        self.sound.assert_called_once()

    def test_playlist_formats_and_paging(self):
        self.sp.playlist_items.side_effect = [
            {"items": [None, {"track": None}, {"track": {"type":"episode"}},
                       {"track": {"type":"track","uri":"spotify:track:a"}}], "next":"more"},
            {"items": [{"item": {"type":"track","uri":"spotify:track:b"}},
                       {"track": {"type":"track","uri":"spotify:track:c","is_local":True}}]}]
        self.assertEqual(player._fetch_track_uris(self.sp, "spotify:playlist:" + "a"*22),
                         ["spotify:track:a","spotify:track:b"])
