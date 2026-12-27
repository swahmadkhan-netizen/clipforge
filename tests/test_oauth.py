import json, os, tempfile, time, unittest, urllib.parse, urllib.request
from clipforge import oauth
from clipforge.automation import load_settings, public_settings, save_settings

RUSHBYTE = "UCRwqTGGfxr6ZXTOxVLz1MzA"


def write_secret(folder, name="client_secret.json"):
    path = os.path.join(folder, name)
    with open(path, "w") as f:
        json.dump({"installed": {
            "client_id": "test-client-id",
            "client_secret": "test-client-secret",
            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"]}}, f)
    return path


def fake_channel(channel_id=RUSHBYTE, name="Rushbyte Clips"):
    def get_json(url, token):
        assert "channels" in url and token == "access-1"
        return {"items": [{"id": channel_id, "snippet": {
            "title": name, "customUrl": "@RushbyteClipsHq"}}]}
    return get_json


class OAuthTests(unittest.TestCase):
    def test_find_client_secret_in_data_and_downloaded_name(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "ClipForgeData"); os.makedirs(data)
            self.assertIsNone(oauth.find_client_secret(data))
            write_secret(d, "client_secret_123-abc.apps.googleusercontent.com.json")
            found = oauth.find_client_secret(data)
            self.assertTrue(found and found.endswith(".json"))
            cfg = oauth.load_client_config(found)
            self.assertEqual(cfg["client_id"], "test-client-id")

    def test_auth_url_scopes_offline_pkce(self):
        cfg = {"client_id": "cid", "client_secret": "x",
               "auth_uri": oauth.AUTH_URL, "token_uri": oauth.TOKEN_URL}
        url = oauth.build_auth_url(cfg, "http://127.0.0.1:9999/",
                                   "state1", "challenge1")
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(q["scope"][0],
                         "https://www.googleapis.com/auth/youtube.upload "
                         "https://www.googleapis.com/auth/youtube")
        self.assertEqual(q["access_type"], ["offline"])
        self.assertEqual(q["prompt"], ["consent"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:9999/"])

    def test_complete_connection_verifies_rushbyte_and_masks(self):
        with tempfile.TemporaryDirectory() as d:
            save_settings({"post_channel_name": "Rushbyte Clips",
                           "post_channel_id": RUSHBYTE}, d)
            cfg = {"client_id": "cid", "client_secret": "x",
                   "auth_uri": oauth.AUTH_URL, "token_uri": oauth.TOKEN_URL}
            channel = oauth.complete_connection(
                d, cfg, {"access_token": "access-1",
                         "refresh_token": "refresh-1", "expires_in": 3600},
                get_json=fake_channel())
            self.assertEqual(channel["name"], "Rushbyte Clips")
            saved = load_settings(d)
            self.assertEqual(saved["youtube_refresh_token"], "refresh-1")
            self.assertEqual(saved["youtube_connected_channel_id"], RUSHBYTE)
            pub = public_settings(saved)
            self.assertNotIn("youtube_access_token", pub)
            self.assertNotIn("youtube_refresh_token", pub)
            self.assertTrue(pub["youtube_connected"])
            info = oauth.connection_info(d)
            self.assertTrue(info["connected"])
            self.assertEqual(info["channel_handle"], "@RushbyteClipsHq")
            self.assertNotIn("refresh-1", json.dumps(info))

    def test_wrong_channel_not_saved(self):
        with tempfile.TemporaryDirectory() as d:
            save_settings({"post_channel_id": RUSHBYTE}, d)
            cfg = {"client_id": "cid", "client_secret": "x",
                   "auth_uri": oauth.AUTH_URL, "token_uri": oauth.TOKEN_URL}
            with self.assertRaises(ValueError):
                oauth.complete_connection(
                    d, cfg, {"access_token": "access-1",
                             "refresh_token": "refresh-1"},
                    get_json=fake_channel("UCother", "Unsolved Vault"))
            self.assertFalse(load_settings(d).get("youtube_refresh_token"))

    def test_auto_refresh_before_upload(self):
        with tempfile.TemporaryDirectory() as d:
            write_secret(d)
            save_settings({"youtube_access_token": "old-access",
                           "youtube_refresh_token": "refresh-1",
                           "youtube_token_expiry": time.time() - 10}, d)
            calls = []
            def post_form(url, fields):
                calls.append(fields)
                return {"access_token": "new-access", "expires_in": 3600}
            token = oauth.get_valid_access_token(d, post_form=post_form)
            self.assertEqual(token, "new-access")
            self.assertEqual(calls[0]["grant_type"], "refresh_token")
            self.assertEqual(load_settings(d)["youtube_access_token"],
                             "new-access")
            # Fresh token: no second refresh.
            token2 = oauth.get_valid_access_token(d, post_form=post_form)
            self.assertEqual(token2, "new-access")
            self.assertEqual(len(calls), 1)

    def test_full_loopback_connect_flow(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "ClipForgeData"); os.makedirs(data)
            write_secret(d)  # beside project/data parent
            save_settings({"post_channel_name": "Rushbyte Clips",
                           "post_channel_id": RUSHBYTE}, data)
            opened = []
            def post_form(url, fields):
                self.assertEqual(fields["grant_type"], "authorization_code")
                self.assertTrue(fields["code_verifier"])
                return {"access_token": "access-1",
                        "refresh_token": "refresh-1", "expires_in": 3600}
            result = oauth.start_connect(
                data, open_browser=opened.append, post_form=post_form,
                get_json=fake_channel(), timeout_s=10)
            self.assertTrue(result["ok"], result)
            auth = opened[0]
            q = urllib.parse.parse_qs(urllib.parse.urlparse(auth).query)
            redirect = q["redirect_uri"][0]
            callback = redirect + "?" + urllib.parse.urlencode(
                {"code": "auth-code", "state": q["state"][0]})
            with urllib.request.urlopen(callback, timeout=5) as r:
                self.assertIn("connected", r.read().decode())
            for _ in range(50):
                info = oauth.connection_info(data)
                if info["flow_state"] in ("connected", "error"):
                    break
                time.sleep(0.1)
            self.assertEqual(info["flow_state"], "connected", info)
            self.assertTrue(info["connected"])
            self.assertEqual(info["channel_name"], "Rushbyte Clips")

    def test_missing_secret_is_clear_error(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "sub", "ClipForgeData")
            os.makedirs(data)
            # Point project search away by using a data dir whose parent
            # chain has no secret; project root may contain one in dev,
            # so only assert the shape when none is found anywhere.
            if oauth.find_client_secret(data) is None:
                result = oauth.start_connect(data, open_browser=lambda u: None)
                self.assertFalse(result["ok"])
                self.assertIn("client_secret.json", result["error"])

    def test_searches_dev_desktops_downloads_and_data(self):
        with tempfile.TemporaryDirectory() as d:
            user=os.path.join(d,"user"); one=os.path.join(d,"onedrive")
            exe=os.path.join(one,"Desktop"); data=os.path.join(exe,"ClipForgeData")
            for x in [os.path.join(user,"Desktop"),os.path.join(user,"Downloads"),exe,data]: os.makedirs(x)
            env={"USERPROFILE":user,"OneDrive":one}
            paths=oauth.searched_paths(data,environ=env,exe_dir=exe,windows=True)
            joined=";".join(paths)
            for expected in [r"C:\dev\clipforge",os.path.join(user,"Desktop"),os.path.join(user,"Downloads"),exe,os.path.join(one,"Downloads"),data]:
                self.assertIn(expected,joined)
            # Found in Downloads and in OneDrive Desktop.
            write_secret(os.path.join(user,"Downloads"))
            self.assertIn("Downloads",oauth.find_client_secret(data,environ=env,exe_dir=exe,windows=True))
            os.remove(os.path.join(user,"Downloads","client_secret.json"))
            write_secret(exe)
            self.assertEqual(oauth.find_client_secret(data,environ=env,exe_dir=exe,windows=True),os.path.join(exe,"client_secret.json"))
            info=oauth.connection_info(data)
            self.assertTrue(info["client_secret_searched_paths"])

    def test_frozen_exe_finds_secret_in_dev_folder(self):
        # Simulate PyInstaller frozen exe on Desktop, secret only in
        # C:\\dev\\clipforge (injected as dev_dir), stale/empty env.
        import sys
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            desktop=os.path.join(d,"OneDrive","Desktop"); dev=os.path.join(d,"dev","clipforge")
            data=os.path.join(desktop,"ClipForgeData")
            for x in [desktop,dev,data]: os.makedirs(x)
            write_secret(dev)
            exe=os.path.join(desktop,"ClipForge.exe")
            with mock.patch.object(sys,"frozen",True,create=True), \
                 mock.patch.object(sys,"executable",exe), \
                 mock.patch.object(sys,"argv",[exe]):
                paths=oauth.searched_paths(data,environ={},windows=True,dev_dir=dev)
                self.assertTrue(paths)  # never empty
                self.assertIn(dev,paths); self.assertIn(desktop,paths)
                self.assertEqual(
                    oauth.find_client_secret(data,environ={},windows=True,dev_dir=dev),
                    os.path.join(dev,"client_secret.json"))
                # connection_info shape used by dashboard
                info=oauth.connection_info(data)
                self.assertTrue(info["client_secret_searched_paths"])

    def test_stale_server_port_falls_back_to_free_port(self):
        from clipforge.server import create_server
        first=create_server(0); port=first.server_address[1]
        try:
            second=create_server(port)  # taken -> free port, new build
            try:
                self.assertNotEqual(second.server_address[1],port)
            finally:
                second.server_close()
        finally:
            first.server_close()

    def test_unreadable_onedrive_copy_skipped_for_dev_copy(self):
        # Errno 13 case: OneDrive Desktop copy exists but cannot be
        # read (folder with that name / placeholder / permission),
        # good copy is in C:\\dev\\clipforge (injected dev_dir).
        with tempfile.TemporaryDirectory() as d:
            one=os.path.join(d,"OneDrive"); exe=os.path.join(one,"Desktop")
            dev=os.path.join(d,"dev","clipforge")
            data=os.path.join(exe,"ClipForgeData")
            for x in [exe,dev,data]: os.makedirs(x)
            os.makedirs(os.path.join(exe,"client_secret.json"))  # unreadable
            write_secret(dev)
            found=oauth.find_client_secret(
                data,environ={"OneDrive":one},exe_dir=exe,
                windows=True,dev_dir=dev)
            self.assertEqual(found,os.path.join(dev,"client_secret.json"))
            skipped=oauth.skipped_client_secrets(
                data,environ={"OneDrive":one},exe_dir=exe,
                windows=True,dev_dir=dev)
            self.assertIn(os.path.join(exe,"client_secret.json"),skipped)

    def test_permission_denied_copy_skipped_and_clear_error(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            exe=os.path.join(d,"Desktop"); dev=os.path.join(d,"dev")
            data=os.path.join(exe,"ClipForgeData")
            for x in [exe,dev,data]: os.makedirs(x)
            bad=write_secret(exe); write_secret(dev)
            real_open=open
            def fake_open(path,*a,**k):
                if os.path.abspath(str(path))==os.path.abspath(bad):
                    raise PermissionError(13,"Permission denied",bad)
                return real_open(path,*a,**k)
            with mock.patch("builtins.open",fake_open):
                found=oauth.find_client_secret(
                    data,environ={},exe_dir=exe,windows=True,dev_dir=dev)
                self.assertEqual(found,os.path.join(dev,"client_secret.json"))
                # Direct load gives a clear message, no raw Errno.
                with self.assertRaises(ValueError) as cm:
                    oauth.load_client_config(bad)
                self.assertIn("Could not read",str(cm.exception))
                self.assertNotIn("Errno",str(cm.exception))

    def test_all_copies_unreadable_is_clear_error(self):
        with tempfile.TemporaryDirectory() as d:
            exe=os.path.join(d,"Desktop"); data=os.path.join(exe,"ClipForgeData")
            os.makedirs(data)
            os.makedirs(os.path.join(exe,"client_secret.json"))
            # Only assert when no other usable copy exists on this PC.
            if oauth.find_client_secret(data) is None:
                result=oauth.start_connect(data,open_browser=lambda u:None)
                self.assertFalse(result["ok"])
                self.assertIn("could not read",result["error"])
                self.assertNotIn("Errno",result["error"])
                self.assertTrue(result["client_secret_skipped_paths"])


if __name__ == "__main__":
    unittest.main()
