import unittest

from server import permitted, private_client, private_subnet


class DashboardAccess(unittest.TestCase):
    def test_local_default_and_container_health(self):
        self.assertTrue(permitted('172.17.0.1','127.0.0.1:8765',8765,None))
        self.assertFalse(permitted('8.8.8.8','127.0.0.1:8765',8765,None))
        self.assertFalse(permitted('10.42.0.21','10.42.0.10:8765',8765,None))
        self.assertTrue(permitted('127.0.0.1','127.0.0.1:8765',8765,private_subnet('10.42.0.0/24')))

    def test_subnet_and_host(self):
        subnet=private_subnet('10.42.0.0/24')
        for host in ('10.42.0.10:8765','127.0.0.2:8765'):
            self.assertTrue(permitted('10.42.0.12',host,8765,subnet))
            for peer in ('10.42.1.10','10.42.2.10','172.17.0.1'):
                self.assertFalse(permitted(peer,host,8765,subnet))
        for host in (None,'example.net:8765','10.42.0.10:80','10.42.1.10:8765'):
            self.assertFalse(permitted('10.42.0.12',host,8765,subnet))

    def test_invalid_subnets(self):
        for cidr in ('0.0.0.0/0','8.8.8.0/24','::/0','10.42.0.1/24','invalid'):
            with self.assertRaises(ValueError):
                private_subnet(cidr)

    def test_workstation_exception_only_changes_peer_access(self):
        subnet=private_subnet('10.42.0.0/24')
        client=private_client('10.42.2.10')
        host='10.42.0.10:8765'
        for peer in ('10.42.2.10','10.42.0.12'):
            self.assertTrue(permitted(peer,host,8765,subnet,client))
        for peer in ('10.42.2.9','10.42.2.11','10.42.1.10'):
            self.assertFalse(permitted(peer,host,8765,subnet,client))
        for other in ('10.42.2.10:8765','10.42.0.10:80','example.com:8765'):
            self.assertFalse(permitted('10.42.2.10',other,8765,subnet,client))
        self.assertFalse(permitted('10.42.2.10',host,8765,subnet,private_client('')))

    def test_invalid_workstation(self):
        for value in ('10.42.2.0/24','8.8.8.8','::1','invalid','127.0.0.1'):
            with self.assertRaises(ValueError):
                private_client(value)

    def test_explicit_hosts_keep_peer_and_port_checks(self):
        from server import trusted_origins
        origins=trusted_origins('https://Video.example:443, http://encoder:9090')
        self.assertEqual(origins,{'video.example':'https','encoder:9090':'http'})
        subnet=private_subnet('192.168.22.0/24')
        def allow(host,peer='192.168.22.4'):
            return permitted(peer,host,8765,subnet,None,origins,9090)
        for host in ('video.example','Encoder:9090','192.168.22.16:9090'):
            self.assertTrue(allow(host))
            self.assertFalse(allow(host,'192.168.23.4'))
        for host in ('video.example:9090','other.video.example','encoder','192.168.22.16:8765'):
            self.assertFalse(allow(host))
        self.assertTrue(allow('127.0.0.1:8765','127.0.0.1'))
        self.assertTrue(permitted('192.168.22.4','192.168.22.16',8765,subnet,public_port=80))
        self.assertTrue(permitted('172.17.0.1','127.0.0.1',8765,None,public_port=80))

    def test_reject_invalid_origins(self):
        from server import trusted_origins
        for value in ('*','https://*.example','http://login@proxy','https://host/path',
                      'https://host?token=abc','http://proxy:0','http://x:99999',
                      'https://host,http://host','http://a..b','ftp://proxy'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                trusted_origins(value)

    def test_proxy_login_requires_matching_origin_and_secure_cookie(self):
        from http.client import HTTPConnection
        from http.server import ThreadingHTTPServer
        from pathlib import Path
        import json
        import tempfile
        import threading
        import server

        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1',0),server.Handler) as app:
            app.origins=server.trusted_origins('https://video.home.arpa')
            app.allowed_subnet=app.allowed_client=None
            app.public_port=9090
            app.auth=server.DashboardAuth(Path(tmp))
            thread=threading.Thread(target=app.serve_forever,daemon=True)
            thread.start()
            try:
                for origin,status in [('http://video.home.arpa',403),('https://video.home.arpa',200)]:
                    conn=HTTPConnection('127.0.0.1',app.server_port,timeout=3)
                    try:
                        conn.request('POST','/api/session',
                                     json.dumps(dict(action='setup',code=app.auth.bootstrap.read_text(),
                                                     newPassword='temporary example')),
                                     {'Host':'video.home.arpa','Origin':origin,'Content-Type':'application/json'})
                        response=conn.getresponse()
                        self.assertEqual(response.status,status)
                        if status==200:self.assertIn('; Secure',response.getheader('Set-Cookie'))
                        response.read()
                    finally:
                        conn.close()
            finally:
                app.shutdown()
                thread.join()
