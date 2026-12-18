"""Artwork behaviour with isolated files and fake library responses only."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import artwork as a

class ArtworkTest(unittest.TestCase):
    def setUp(self):
        lab=Path(__file__).resolve().parents[1]/'.lab'
        lab.mkdir(exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=lab)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.cache=self.root/'art'
        self.cache.mkdir()
        self.art=a.Artwork(self.root,self.cache,threading.Lock())
        self.server='http://127.0.0.1:12345'
        self.key='private-test-only'
        self.request=dict(action='connect',url=self.server,key=self.key)
        self.show=dict(title='Example',path='Example (2026)/Season 1/Example.S01E01.mkv',scope='b'*20,type='TV')
        self.match=dict(Id='a'*32,Name='Example',ProductionYear=2026,Type='Series',ImageTags={'Thumb':'abc'})
        self.get=patch.object(a,'fetch')
        self.fetch=self.get.start()
        self.addCleanup(self.get.stop)
        self.fetch.return_value=[]

    def test_key_not_in_public_settings_or_reused_on_changed_server(self):
        self.art.configure({**self.request,'action':'test'})
        self.assertFalse(self.art.file.exists())
        status=self.art.configure(self.request)
        self.assertTrue(status['configured'])
        self.assertNotIn(self.key,json.dumps(status))
        self.assertEqual(self.art.file.stat().st_mode&0o777,0o600)
        restored=a.Artwork(self.root,self.cache,threading.Lock())
        self.assertEqual(restored.public(),status)
        self.fetch.reset_mock()
        with self.assertRaises(ValueError):
            restored.configure(dict(action='test',url=self.server+'/other'))
        self.fetch.assert_not_called()
        restored.configure(dict(action='disconnect'))
        self.assertFalse(restored.file.exists())

    def test_year_ambiguity_and_path(self):
        other={**self.match,'ProductionYear':2000}
        self.assertEqual(a.choose([other,self.match],self.show),self.match)
        untagged={**self.show,'path':'Example/Season 1/Example.S01E01.mkv'}
        self.assertIsNone(a.choose([self.match,other],untagged))
        path={**self.match,'Path':'/tv/Example'}
        self.assertEqual(a.choose([other,path],untagged),path)

    def test_movie_search_strips_release_tags_and_checks_the_year(self):
        self.art.configure(self.request)
        movie=dict(title='Sunrise 2026 REPACK 1080p WEB-DL',type='Movie',scope='2'*20,
                   path='Sunrise (2026)/Sunrise.2026.REPACK.1080p.WEB-DL.mkv')
        result={**self.match,'Name':'Sunrise','Type':'Movie','Path':'/server/Movies/Sunrise.2026.REPACK.1080p.WEB-DL.mkv'}
        wrong={**result,'ProductionYear':1927}
        self.assertIsNone(a.choose([wrong],movie))
        self.assertIsNone(a.choose([result,result],movie))
        self.fetch.side_effect=[[wrong,result],b'cover']
        self.assertEqual(self.art.lookup(movie),b'cover')
        self.assertEqual(self.fetch.call_args_list[1].args[3]['SearchTerm'],'Sunrise')
        self.assertTrue(self.fetch.call_args.args[2].endswith('/Images/Thumb'))

    def test_movie_years_in_titles_and_in_folder_names(self):
        for path,title,year in [
            ('1917.2019.PROPER.1080p.x265.mkv','1917',2019),
            ('2001.A.Space.Odyssey.1968.720p.mp4','2001 A Space Odyssey',1968),
            ('Blade.Runner.2049.2017.BluRay.mkv','Blade Runner 2049',2017),
            ('1917.mkv','1917',None),
            ('Sunrise (1927)/1927 Sunrise.mkv','Sunrise',1927),
            ('Sunrise (1927)/Sunrise.mkv','Sunrise',1927),
            ('Sunrise (1927)/Sunrise 2026 1080p.mkv','Sunrise',2026),
            ('Sunrise (1927)/Sample/Sunrise.1927.1080p.sample.mkv','Sunrise',1927),
            ('The_Film_(2024)_1080p.mkv','The Film',2024),
            ('The Film/The Film [ID-123].mp4','The Film',None),
            ('The Film WEB-DL 1080p.mkv','The Film',None),
        ]:
            with self.subTest(path=path):
                self.assertEqual(a.movie_identity(Path(path)),(title,year))

    def test_one_image_per_series_and_cache_clear(self):
        self.art.configure(self.request)
        self.fetch.side_effect=[[self.match],b'image']
        self.assertEqual(self.art.lookup(self.show),b'image')
        self.assertEqual(self.art.lookup({**self.show,'path':'Example/Season 2/another.mkv'}),b'image')
        self.assertEqual(self.fetch.call_count,3)
        self.assertEqual(self.fetch.call_args_list[1].args[3]['IncludeItemTypes'],'Series')
        self.assertTrue(self.fetch.call_args.args[2].endswith('/Images/Thumb'))
        (self.cache/'other.webp').write_bytes(b'keep')
        self.art.configure(dict(action='clear'))
        self.assertEqual([x.name for x in self.cache.iterdir()],['other.webp'])

    def test_outage_and_invalid_key(self):
        self.art.configure(self.request)
        self.fetch.side_effect=ValueError('Server unavailable')
        self.assertIsNone(self.art.lookup(self.show))
        self.assertIsNone(self.art.lookup(self.show))
        self.assertEqual(self.fetch.call_count,2)
        with self.assertRaises(ValueError):
            self.art.configure({**self.request,'key':'other'})
        self.assertEqual(self.art.config['key'],self.key)

    def test_migrate_connection_preserve_cache_and_sources(self):
        self.art.file.write_text(json.dumps(dict(url=self.server,key=self.key,version='1'*12)))
        (self.cache/('jf-'+'1'*12+'-'+self.show['scope']+'.webp')).write_bytes(b'jellyfin')
        art=a.Artwork(self.root,self.cache,threading.Lock())
        self.assertEqual(art.lookup(self.show),b'jellyfin')
        self.assertEqual(art.public()['usedBytes'],8)
        art.configure(dict(action='preferences',sources=['frame','tmdb'],limitMB=1000))
        restored=a.Artwork(self.root,self.cache,threading.Lock())
        self.assertEqual(restored.public()['sources'],['tmdb','frame'])
        self.assertEqual(restored.public()['limitMB'],1000)
        self.assertTrue(restored.public()['configured'])
        self.assertIsNone(restored.lookup(self.show))
        self.fetch.assert_not_called()
        restored.configure(dict(action='preferences',sources=['jellyfin'],limitMB=1))
        self.assertEqual(restored.lookup(self.show),b'jellyfin')

    def test_tighten_limit_and_clear_only_managed_files(self):
        import os
        old=self.cache/('tmdb-'+'e'*20+'.img')
        new=self.cache/('b'*20+'.webp')
        extra=self.cache/'example.webp'
        extra.write_bytes(b'private')
        link=self.cache/('d'*20+'.webp')
        link.symlink_to(extra)
        old.write_bytes(b'a'*600000)
        os.utime(old,(1,1))
        self.art.images.refresh()
        self.art.images.save(new,b'b'*500000)
        self.assertEqual(self.art.public()['usedBytes'],1100000)
        r=self.art.configure(dict(action='preferences',limitMB=1,sources=['tmdb','frame']))
        self.assertFalse(old.exists())
        self.assertEqual((r['imageCount'],r['usedBytes']),(1,500000))
        self.art.images.save(old,b'c'*600000)
        self.assertFalse(new.exists())
        self.assertEqual(self.art.public()['usedBytes'],600000)
        r=self.art.configure(dict(action='clear'))
        self.assertEqual((r['usedBytes'],r['imageCount'],r['limitMB']),(0,0,1))
        self.assertEqual(extra.read_bytes(),b'private')
        self.assertTrue(link.is_symlink())

    def test_reject_invalid_preferences(self):
        before=self.art.public()
        for limit in [0,1001,3.1,-1,True,'1',None]:
            with self.assertRaises(ValueError):
                self.art.configure(dict(action='preferences',limitMB=limit,sources=['frame']))
        for selected in [[],['local'],['frame','frame'],'tmdb',None]:
            with self.assertRaises(ValueError):
                self.art.configure(dict(action='preferences',limitMB=10,sources=selected))
        self.assertEqual(self.art.public(),before)

    @patch('artwork.tmdb_request')
    def test_tmdb_priority_match_tv_and_private_key(self,get):
        self.art.configure(self.request)
        get.return_value={'images':{'backdrop_sizes':['w780']}}
        response=self.art.configure(dict(action='tmdbConnect',token='example-token'))
        self.assertNotIn('example-token',json.dumps(response))
        self.assertTrue(response['tmdbConfigured'])
        self.assertEqual(self.art.file.stat().st_mode&0o777,0o600)
        restored=a.Artwork(self.root,self.cache,threading.Lock())
        self.fetch.reset_mock()
        tv=dict(name='Example',first_air_date='2026-09-02',backdrop_path='/tv.jpg')
        get.side_effect=[dict(results=[dict(tv,first_air_date='2010-04-02'),tv]),b'image']
        self.assertEqual(restored.lookup(self.show),b'image')
        self.assertEqual(restored.lookup(self.show),b'image')
        self.fetch.assert_not_called()
        self.assertEqual(get.call_args_list[-2].args,('example-token','/3/search/tv',
                         dict(query='Example',first_air_date_year=2026,include_adult='false')))
        get.assert_called_with(None,'/t/p/w780/tv.jpg',image=True)
        restored.configure(dict(action='tmdbDisconnect'))
        self.assertTrue(restored.public()['configured'])
        self.assertFalse(restored.public()['tmdbConfigured'])

    @patch('artwork.tmdb_request')
    def test_tmdb_movie_poster_ambiguity_and_invalid_path(self,get):
        movie=dict(type='Movie',path='Sunrise.1927.1080p.mkv')
        match=dict(title='Sunrise',release_date='1927-09-23',backdrop_path='//foreign/a.jpg',poster_path='/valid.jpg')
        get.side_effect=[dict(results=[match,match]),dict(results=[match]),b'poster']
        self.assertIsNone(a.tmdb_image('tok',movie))
        self.assertEqual(a.tmdb_image('tok',movie),b'poster')
        self.assertEqual(get.call_args_list[0].args[1:],('/3/search/movie',
                         dict(query='Sunrise',primary_release_year=1927,include_adult='false')))
        get.assert_called_with(None,'/t/p/w342/valid.jpg',image=True)

    @patch('artwork.tmdb_request',side_effect=ValueError('timeout'))
    def test_tmdb_error_falls_back_and_cools_down(self,get):
        self.art.configure(self.request)
        self.art.env_token='private-env-only'
        self.assertNotIn('private-env-only',json.dumps(self.art.public()))
        self.fetch.side_effect=[[self.match],b'jf']
        self.assertEqual(self.art.lookup(self.show),b'jf')
        self.assertEqual(self.art.lookup(self.show),b'jf')
        get.assert_called_once()
        self.art.configure(dict(action='preferences',sources=['frame'],limitMB=500))
        self.assertNotIn('private-env-only',self.art.file.read_text())
        self.assertIsNone(self.art.lookup(self.show))
        get.assert_called_once()

    @patch('artwork.http.client.HTTPSConnection')
    def test_tmdb_transport_cdn_is_unauthenticated(self,https):
        response=https.return_value.getresponse.return_value
        response.status=200
        response.read.return_value=b'{"results":[]}'
        a.tmdb_request('private.token','/3/search/tv',dict(query='A Show'))
        https.return_value.request.assert_called_with('GET','/3/search/tv?query=A+Show',
            headers={'Authorization':'Bearer private.token'})
        response.read.return_value=b'\xff\xd8\xfftest'
        a.tmdb_request(None,'/t/p/w780/img.jpg',image=True)
        https.assert_called_with('image.tmdb.org',timeout=4)
        https.return_value.request.assert_called_with('GET','/t/p/w780/img.jpg',headers={})
        response.status=302
        with self.assertRaises(ValueError): a.tmdb_request('token','/3/configuration')
