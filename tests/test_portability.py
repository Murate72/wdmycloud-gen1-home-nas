import importlib.util
import json
import pathlib
import struct
import sys
import tempfile
import unittest
import zlib
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
import settings
import wd_netbird_access as nb


def module(name, file):
    spec=importlib.util.spec_from_file_location(name, ROOT/file)
    result=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


installer=module('installer','scripts/install.py')
generator=module('generator','scripts/generate-local.py')
boot=module('boot','scripts/build-boot-environment.py')


def example(lan='192.168.50.0/24', mount='/srv/data'):
    return {'lan':lan,'data_mount':mount,'disk':'/dev/disk/by-id/ata-EXAMPLE-DISK', 'interface':'eth0', 'netbird':None}


class Configuration(unittest.TestCase):
    def test_distinct_targets(self):
        for cfg in (example(),example('10.22.7.0/24','/mnt/archive')):
            with self.subTest(cfg=cfg):
                settings.validated(cfg)
                files=generator.render(cfg,wwn='0x1234567890abcdef')
                self.assertIn(cfg['lan'], files['smb.conf'])
                self.assertIn(cfg['data_mount']+'/shares/Public', files['registry.conf'])
                self.assertIn('aio read size = 0', files['smb.conf'])
                self.assertIn('read only = yes', files['registry.conf'])
                self.assertIn('ATTR{queue/read_ahead_kb}="1024"',files['99-wd-hdd-read-ahead.rules'])
                self.assertLess(files['nftables.conf'].index(nb.GUARD),files['nftables.conf'].index('ct state established'))

    def test_reject_untrusted_inputs(self):
        for edits in ({'lan':'8.8.8.0/24'},{'interface':'eth0;id'},{'disk':'/tmp/x'},{'data_mount':'/srv/../data'}, {'netbird':{'nas_id':'example-peer','approved_group_id':'example-group','approved_group_name':'Test','nas_ip':'192.168.50.5'}}):
            with self.subTest(edits=edits), self.assertRaises(ValueError): settings.validated(dict(example(),**edits))

    def test_model_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture=pathlib.Path(tmp)/'compatible'
            fixture.write_bytes(b'wdc,mycloud-gen1\0fsl,ls1024a\0')
            self.assertTrue(settings.hardware_supported(fixture))
            fixture.write_bytes(b'wdc,mycloud-gen2\0')
            self.assertFalse(settings.hardware_supported(fixture))

    def test_stage_and_refuse_differing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)
            count=installer.install(example(),root)
            self.assertGreaterEqual(count,10)
            self.assertEqual(json.loads((root/'etc/wd-home-nas/config.json').read_text()),example())
            self.assertTrue((root/'usr/local/share/cockpit/home-nas/app.js').is_file())
            self.assertEqual(installer.install(example(),root),count)
            with self.assertRaises(RuntimeError): installer.install(example('10.2.3.0/24'),root)


class NetBird(unittest.TestCase):
    def setUp(self):
        self.config=dict(example(),netbird={'nas_id':'test-nas-id','approved_group_id':'test-group-id','approved_group_name':'Test approved','nas_ip':'100.64.50.10'})
        nb.configure(settings.validated(self.config))

    def test_share_boundaries(self):
        users={'owner':{},'guest':{},'blocked':{'is_blocked':True}}
        peers={'a':{'user_id':'owner','ip':'100.64.50.11'},'b':{'user_id':'guest','ip':'100.64.50.12'},'c':{'user_id':'blocked','ip':'100.64.50.13'}}
        mapped={'users':{'owner':{'account':'account1','shares':['Public','Private']}, 'guest':{'account':'','shares':['Public','Private']}, 'blocked':{'account':'','shares':['Public']}},'approved':['a','b','c']}
        shares={'Public':{'guest ok':'yes'}, 'Private':{'valid users':'account1'}}
        ips,per_share=nb.desired(mapped,users,peers,shares)
        self.assertEqual(set(ips),{'a','b'})
        self.assertEqual(per_share['Public'],['100.64.50.11','100.64.50.12'])
        self.assertEqual(per_share['Private'],['100.64.50.11'])
        self.assertFalse(nb.eligible({'valid users':'@group'},'account1'))

    def test_firewall_and_samba(self):
        old=generator.render(self.config)['nftables.conf']
        changed=nb.firewall_text(old,['100.64.50.11'])
        self.assertIn('ip daddr 100.64.50.10 tcp dport 445',changed)
        self.assertLess(changed.index(nb.COMMENT),changed.index(nb.GUARD))
        self.assertEqual(nb.firewall_text(changed,[]),old)
        self.assertEqual(nb.samba_text('[global]\n hosts allow = 127.0.0.1 192.168.50.0/24 100.64.50.11\n',['100.64.50.12']), '[global]\n hosts allow = 127.0.0.1 192.168.50.0/24 100.64.50.12\n')
        with self.assertRaises(ValueError): nb.peer_ip({'ip':'100.64.50.10'})

    def test_cloud_identity_and_reuse(self):
        conn=Mock()
        responses=[[{'id':'owner','role':'owner'}],[{'id':'test-nas-id','ip':'100.64.50.10'}],{'name':'Test approved','peers':[],'resources':[]}]
        conn.getresponse.side_effect=[Mock(status=200,read=Mock(return_value=json.dumps(r).encode())) for r in responses]
        with patch.object(nb,'NetBirdConnection',return_value=conn) as factory:
            users,peers,approved=nb.snapshot(token='fixture-only')
        self.assertEqual(set(users),{'owner'}); self.assertEqual(approved,set())
        factory.assert_called_once(); conn.close.assert_called_once()

    def test_wrong_cloud_group(self):
        with patch.object(nb,'api',side_effect=[[],[{'id':'test-nas-id','ip':'100.64.50.10'}],{'name':'Wrong group','peers':[]}]):
            with self.assertRaises(RuntimeError): nb.snapshot(token='fixture-only')


class BootImages(unittest.TestCase):
    @staticmethod
    def kernel():
        payload=b'test-kernel-payload'
        fields=[0x27051956,0,0,len(payload),0x8000,0x8000,zlib.crc32(payload)]
        hdr=struct.pack('>7I4B32s',*fields,5,2,2,0,b'Fixture')
        fields[1]=zlib.crc32(hdr)
        return struct.pack('>7I4B32s',*fields,5,2,2,0,b'Fixture')+payload

    @staticmethod
    def env():
        script=b'#!/bin/sh\necho fixture\n'
        body=struct.pack('<4I',0x67a8c78d,len(script),1,0)+script+bytes((-len(script))%4)
        head=struct.pack('<6I',0x798fba79,0,zlib.crc32(body),len(body),0,0)
        return (head+struct.pack('<I',zlib.crc32(head))+body).ljust(boot.ENV_SIZE,b'\xff')

    def test_generate_validated(self):
        stock=self.env()
        files=boot.generate(self.kernel(),stock,stock,'12345678-02','12345678-01')
        self.assertEqual(len(files['sda7-hdd.img']),boot.ENV_SIZE)
        self.assertEqual(len(files['sda6-prefix.img']),boot.SLOT_PREFIX)
        self.assertIn(b'root=PARTUUID=12345678-02',files['boot.sh'])
        self.assertIn(b'root=PARTUUID=12345678-01',files['boot.sh'])
        self.assertIn(b'wd_autoboot=hdd-probe',files['startup.sh'])

    def test_invalid_inputs_rejected(self):
        stock=self.env(); kernel=self.kernel()
        for args in ((kernel[:-1],stock,stock,'12345678-02','12345678-01'),(kernel,stock,b'x'*len(stock),'12345678-02','12345678-01'),(kernel,stock,stock,'invalid;id','12345678-01')):
            with self.subTest(), self.assertRaises(ValueError): boot.generate(*args)


if __name__=='__main__': unittest.main()
