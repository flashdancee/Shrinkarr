import unittest

from server import permitted, private_client, private_subnet


class DashboardAccess(unittest.TestCase):
    def test_local_default_and_container_health(self):
        self.assertTrue(permitted('172.17.0.1','127.0.0.1:8765',8765,None))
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
