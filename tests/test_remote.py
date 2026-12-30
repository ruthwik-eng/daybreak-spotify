import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import spotify_remote_agent as agent
from google.api_core.exceptions import FailedPrecondition


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.ref, self.sp = Mock(), Mock()
        self.row = dict(status="sent", action="next", session="current", requestedAt=self.now)
        self.ref.get.return_value = Mock(read_time=self.now, update_time=self.now,
                                         to_dict=lambda: self.row)
        self.ref.update.return_value.update_time = self.now

    def dispatch(self):
        agent.process_command(self.ref, "req", self.sp, session="current")

    def test_claim_before_skip(self):
        self.dispatch()
        self.sp.next_track.assert_called_once_with()
        self.sp.current_playback.assert_not_called()
        states = [call.args[0]["status"] for call in self.ref.update.call_args_list]
        self.assertEqual(states, ["received", "running", "success"])

    def test_claim_race(self):
        def conflict(*args, **kwargs):
            self.row["status"] = "received"
            raise FailedPrecondition("already claimed")
        self.ref.update.side_effect = conflict
        self.dispatch()
        self.sp.next_track.assert_not_called()

    def test_no_replay(self):
        for row in [dict(status="success"), dict(status="running"), dict(session="old"),
                    dict(requestedAt=None), dict(requestedAt=self.now - timedelta(seconds=46))]:
            with patch.dict(self.row, row):
                self.dispatch()
        self.sp.next_track.assert_not_called()

    def test_legacy_device(self):
        self.row.update(requestId="req", action="set_volume", volumePercent=22)
        agent.process_command(self.ref, "req", self.sp, legacy=True)
        self.sp.volume.assert_called_once_with(22)
        self.assertEqual(self.ref.update.call_args.args[0]["commandStatus"], "success")

    def test_volume_is_not_overwritten_before_receipt(self):
        self.row.update(requestId="req", action="set_volume", volumePercent=22)
        with patch.object(agent.alarm, "_is_spotify_running", return_value=False):
            status = agent.spotify_status(None)
        agent.publish_legacy_status(self.ref, status)
        self.assertNotIn("volumePercent", self.ref.update.call_args.args[0])
        self.row.update(completedRequestId="req")
        agent.publish_legacy_status(self.ref, status)
        self.assertIn("volumePercent", self.ref.update.call_args.args[0])

    def test_bad_controls(self):
        for volume in (-1, True, 101):
            with self.assertRaises(ValueError):
                agent.execute_command(self.sp, "set_volume", dict(volumePercent=volume))
        self.sp.current_playback.return_value = {"item":{"id":"a", "duration_ms":1200}}
        with self.assertRaises(ValueError):
            agent.execute_command(self.sp, "seek", dict(positionMs=900, trackId="b"))
        self.sp.seek_track.assert_not_called()

    def test_confirmed_seek(self):
        self.sp.current_playback.return_value = {"item":{"id":"a", "duration_ms":1200},
                                                "device":{"id":"pc"}}
        agent.execute_command(self.sp, "seek", dict(positionMs=900, trackId="a"))
        self.sp.seek_track.assert_called_once_with(900, device_id="pc")

    def test_browse_reads_both_response_formats_and_flags_unavailable(self):
        track = dict(type="track", id="a"*22, name="Example", artists=[{"name":"Artist"}])
        self.sp.playlist_items.return_value = dict(items=[None, {"item":track},
            {"track":dict(track, is_playable=False)}, {"item":dict(track, is_local=True)}],
            total=94, next="more")
        page = agent.track_page(self.sp, "browse_tracks", dict(source="p"*22, offset=50))
        self.assertEqual(page["nextOffset"], 54)
        self.assertEqual([t["available"] for t in page["tracks"]], [True,False])
        self.assertEqual(page["tracks"][0]["artists"], "Artist")
        self.sp.search.return_value = {"tracks":{"items":[track]}}
        page = agent.track_page(self.sp, "search_tracks", dict(query="Artist", offset=0))
        self.assertIsNone(page["nextOffset"])
        self.assertEqual(page["tracks"][0]["name"], "Example")
        with self.assertRaises(ValueError):
            agent.track_page(self.sp, "browse_tracks", dict(source="invalid", offset=0))

    @patch.object(agent.alarm, "library_client")
    def test_liked_songs_read_only_receipt(self, reader):
        reader.return_value.current_user_saved_tracks.return_value = dict(
            items=[{"track":dict(id="a"*22,type="track")}], total=651)
        self.row.update(action="browse_tracks", source="liked", offset=650)
        self.dispatch()
        reader.return_value.current_user_saved_tracks.assert_called_once_with(limit=50, offset=650)
        self.assertEqual(self.ref.update.call_args.args[0]["page"]["total"], 651)
        self.assertEqual(self.sp.mock_calls, [])

    def test_play_selected_track_on_chosen_device_only(self):
        ids=["a"*22, "b"*22]
        self.row.update(action="play_track", deviceId="phone", trackIds=ids)
        self.dispatch()
        self.sp.start_playback.assert_called_once_with(device_id="phone",
            uris=["spotify:track:"+t for t in ids], position_ms=0)
        self.assertEqual(len(self.sp.mock_calls), 1)
        for tracks in ([], ["a"*22,"invalid"], ["a"*22]*51, "a"*22):
            with self.assertRaises(ValueError):
                agent.execute_command(self.sp, "play_track", dict(trackIds=tracks,deviceId="phone"))

    def test_check_is_read_only(self):
        agent.execute_command(self.sp, "check", {})
        self.assertEqual([c[0] for c in self.sp.mock_calls], ["devices"])

    def test_volume_targets_selected_device(self):
        self.row.update(action="set_volume", volumePercent=0, deviceId="phone")
        self.dispatch()
        self.sp.volume.assert_called_once_with(0, device_id="phone")

    @patch.object(agent, "LIBRARY_PREVIEW")
    @patch.object(agent, "create_status_client")
    @patch.object(agent.alarm, "library_client")
    def test_unregistered_account_keeps_preview(self, grant, status, preview):
        grant.return_value.current_user_playlists.side_effect = agent.SpotifyException(
            403, -1, "The user is not registered for this application.")
        status.return_value.current_user_playlists.side_effect = agent.SpotifyException(
            403, -1, "Insufficient scope")
        preview.read_text.return_value = '[{"id":"aaaaaaaaaaaaaaaaaaaaaa","name":"Example"}]'
        result = agent.sync_library_data(self.sp, {"days":{}})
        self.assertFalse(result["libraryConnected"])
        self.assertIn("User Management", result["message"])
        self.assertEqual(len(result["playlists"]), 1)

    def test_library_preview_replaced_after_permission(self):
        preview = [{"id":"a"*22, "name":"Preview"}]
        plan = {"days":{"monday":{"playlist":agent.LIKED_SONGS}}}
        self.sp.current_user_playlists.return_value = {"items":[{"id":"b"*22}]}
        partial = agent.playlist_library(self.sp, plan, preview=preview)
        self.assertFalse(partial["libraryConnected"])
        self.assertEqual(len(partial["playlists"]), 2)
        self.sp.current_user_saved_tracks.assert_not_called()
        self.sp.current_user_saved_tracks.return_value = {"total":153}
        live = agent.playlist_library(self.sp, plan, full_access=True, preview=preview)
        self.assertTrue(live["libraryConnected"])
        self.assertEqual(live["likedCount"], 153)
        self.assertEqual([p["id"] for p in live["playlists"]], ["b"*22])
        self.sp.playlist.assert_not_called()

    def test_library_pages_missing_covers_and_scheduled(self):
        a,b,c=("a"*22,"b"*22,"c"*22)
        cover={"url":"https://i.scdn.co/image/test"}
        self.sp.current_user_playlists.side_effect=[
            {"items":[None,{"id":a,"name":"First","images":[cover]}],"next":"next"},
            {"items":[{"id":b,"name":"Second","images":[]},{"id":a}]}]
        self.sp.playlist.return_value={"id":c,"name":"Third","images":None}
        data=agent.playlist_library(self.sp,{"days":{"day":{"playlist":"spotify:playlist:"+c}}})
        self.assertEqual([i["id"] for i in data["playlists"]],[a,b,c])
        self.assertEqual([i["artwork"] for i in data["playlists"]],[cover["url"],"",""])
        self.sp.current_user_playlists.assert_called_with(limit=50,offset=2)

    @patch.object(agent.alarm, "_is_spotify_running", return_value=True)
    def test_devices_while_playing(self, running):
        pc = dict(id="pc", name="Laptop", type="Computer", is_active=True, volume_percent=47)
        phone = dict(id="phone", name="Phone", type="Smartphone")
        self.sp.current_playback.return_value = dict(device=pc, is_playing=True)
        self.sp.devices.return_value = {"devices": [phone, pc, phone, None, {},
                                                   dict(id="locked", is_restricted=True)]}
        status = agent.spotify_status(self.sp)
        self.assertEqual(status["activeDeviceId"], "pc")
        self.assertEqual([d["id"] for d in status["devices"]], ["phone", "pc"])
        self.sp.devices.side_effect = TimeoutError()
        status = agent.spotify_status(self.sp)
        self.assertTrue(status["deviceError"])
        self.assertEqual(status["volumePercent"], 47)
        self.assertTrue(status["spotifyApiReady"])

    @patch.object(agent.alarm, "_is_spotify_running", return_value=False)
    def test_no_guessing_active_device(self, running):
        self.sp.current_playback.return_value = None
        self.sp.devices.return_value = {"devices":[dict(id="phone",is_active=False)]}
        status = agent.spotify_status(self.sp)
        self.assertIsNone(status["activeDeviceId"])
        self.assertEqual(len(status["devices"]),1)

    @patch.object(agent.time, "sleep")
    def test_confirm_transfer_once(self, sleep):
        phone = dict(id="phone", name="Phone", is_active=False)
        self.sp.devices.side_effect = [{"devices":[phone]}, {"devices":[phone]},
                                       {"devices":[dict(phone,is_active=True)]}]
        self.row.update(action="transfer",deviceId="phone")
        self.dispatch()
        self.sp.transfer_playback.assert_called_once_with(device_id="phone", force_play=False)
        self.sp.start_playback.assert_not_called()
        self.sp.volume.assert_not_called()
        self.assertEqual(self.ref.update.call_args.args[0]["status"],"success")

    @patch.object(agent.time, "sleep")
    def test_unconfirmed_transfer_does_not_repeat(self, sleep):
        self.sp.devices.return_value = {"devices":[dict(id="pc")]}
        with self.assertRaises(agent.DeviceSwitchError):
            agent.switch_device(self.sp,"pc")
        self.sp.transfer_playback.assert_called_once_with(device_id="pc",force_play=False)

    def test_restricted_missing_and_active_targets(self):
        self.sp.devices.return_value = {"devices":[dict(id="tv",is_restricted=True),
                                                   dict(id="laptop",is_active=True)]}
        for target in ("tv","offline","",None):
            with self.assertRaises(agent.DeviceSwitchError):
                agent.switch_device(self.sp,target)
        agent.switch_device(self.sp,"laptop")
        self.sp.transfer_playback.assert_not_called()
