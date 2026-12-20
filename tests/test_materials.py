# SPDX-License-Identifier: AGPL-3.0-only
import base64
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
import pymupdf as fitz
from pathlib import Path
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from pipeline import BookProcessor, CancelledError, _sha256
from presentation_package import PresentationProcessor, preflight_for_render, validate_presentation
from material_collection import CollectionProcessor, validate_collection
from ai_package import build_ai_package

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aXioAAAAASUVORK5CYII=')
P='http://schemas.openxmlformats.org/presentationml/2006/main'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL='http://schemas.openxmlformats.org/package/2006/relationships'


def fixture(path,text='Definition and conditions'):
    """Minimal OOXML data fixture, not a user-facing authored presentation."""
    ns=f'xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}"'
    sp=f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Text"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="100" y="100"/><a:ext cx="800" cy="200"/></a:xfrm></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>'
    picture='<p:pic><p:nvPicPr><p:cNvPr id="3" name="Image"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="rImage"/><a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr><a:xfrm><a:off x="100" y="400"/><a:ext cx="300" cy="200"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    table='<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="Table"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="500" y="400"/><a:ext cx="400" cy="200"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr/><a:tblGrid><a:gridCol w="400"/></a:tblGrid><a:tr h="200"><a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>Value 42</a:t></a:r></a:p></a:txBody><a:tcPr/></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
    tree='<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
    parts={
      '[Content_Types].xml':'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/><Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/><Override PartName="/ppt/notesSlides/notesSlide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/></Types>',
      '_rels/.rels':f'<Relationships xmlns="{REL}"><Relationship Id="rOffice" Type="{R}/officeDocument" Target="ppt/presentation.xml"/></Relationships>',
      'ppt/presentation.xml':f'<p:presentation {ns}><p:sldIdLst><p:sldId id="256" r:id="r1"/></p:sldIdLst><p:sldSz cx="1000" cy="750"/><p:notesSz cx="750" cy="1000"/></p:presentation>',
      'ppt/_rels/presentation.xml.rels':f'<Relationships xmlns="{REL}"><Relationship Id="r1" Type="{R}/slide" Target="slides/slide1.xml"/></Relationships>',
      'ppt/slides/slide1.xml':f'<p:sld {ns}><p:cSld><p:spTree>{tree}{sp}{picture}{table}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>',
      'ppt/slides/_rels/slide1.xml.rels':f'<Relationships xmlns="{REL}"><Relationship Id="rImage" Type="{R}/image" Target="../media/image1.png"/><Relationship Id="rNote" Type="{R}/notesSlide" Target="../notesSlides/notesSlide1.xml"/></Relationships>',
      'ppt/notesSlides/notesSlide1.xml':f'<p:notes {ns}><p:cSld><p:spTree>{tree}{sp.replace(text,"Teacher note")}</p:spTree></p:cSld></p:notes>',
      'ppt/media/image1.png':PNG,
    }
    with zipfile.ZipFile(path,'w') as z:
        for name,data in parts.items(): z.writestr(name,data)
    return path


def fake_render(source,converted,processor):
    preflight_for_render(source)
    converted.mkdir(parents=True,exist_ok=True)
    shutil.copy2(source,converted/'converted.pptx')
    # Existing byte fixture is decoded rather than drawn as a visual asset.
    from PIL import Image
    import io
    with Image.open(io.BytesIO(PNG)) as image:
        image.load()
        image.resize((800,600)).save(converted/'slide_0001.png')
    return converted/'converted.pptx',{'slide_count':1,'engine':'unit-test mock renderer'}


class MaterialsTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.render=mock.patch('presentation_package.render_presentation',side_effect=fake_render)
        self.render.start()

    def tearDown(self):
        self.render.stop()
        self.temp.cleanup()

    def source_package(self,name='test',text='Definition and conditions'):
        source=fixture(self.root/(name+'.pptx'),text)
        result=PresentationProcessor().process(source,self.root/'jobs')
        return source,result.output_dir/'ai_package',result

    def test_extract_text_picture_table_notes_and_portability(self):
        source,package,result=self.source_package()
        records=[json.loads(x) for x in (package/'elements.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(['text','image','table','speaker_note'],[r['type'] for r in records])
        self.assertEqual('Teacher note',records[-1]['text'])
        self.assertEqual([['Value 42']],records[2]['table_rows'])
        self.assertTrue(records[1]['asset_paths'])
        moved=self.root/'moved'
        shutil.copytree(package,moved)
        self.assertTrue(validate_presentation(moved)['passed'])
        self.assertEqual(_sha256(source),_sha256(moved/'source/original.pptx'))

    def test_append_preserves_ids_raw_packages_and_prior_snapshot(self):
        source,package,_=self.source_package()
        raw_hash=_sha256(package/'elements.jsonl')
        collection=CollectionProcessor().create(package,output_root=self.root/'collections')
        old=json.loads((collection/'package.json').read_text(encoding='utf-8'))
        old_data=(collection/old['elements']).read_bytes()
        second=fixture(self.root/'second.pptx','Different conditions')
        CollectionProcessor().append(collection/'manifest.json',[second])
        new=json.loads((collection/'package.json').read_text(encoding='utf-8'))
        self.assertEqual(2,new['revision'])
        self.assertEqual(old_data,(collection/old['elements']).read_bytes())
        self.assertEqual(raw_hash,_sha256(package/'elements.jsonl'))
        records=[json.loads(x) for x in (collection/new['elements']).read_text(encoding='utf-8').splitlines()]
        self.assertEqual('PPT001-S0001-E0001',records[0]['id'])
        self.assertEqual('PPT002-S0001-E0001',records[4]['id'])
        self.assertEqual(2,validate_collection(collection)['source_count'])
        duplicate=CollectionProcessor()
        duplicate.append(collection/'manifest.json',[source,second])
        self.assertEqual(2,json.loads((collection/'package.json').read_text())['revision'])
        moved=self.root/'portable'
        shutil.copytree(collection,moved)
        self.assertTrue(validate_collection(moved)['passed'])

    def test_cancel_copy_keeps_last_good_collection_and_resume(self):
        _,package,_=self.source_package()
        collection=CollectionProcessor().create(package,output_root=self.root/'collections')
        old=(collection/'package.json').read_bytes()
        second=fixture(self.root/'second.pptx','Second source')
        processor=CollectionProcessor()
        def interrupt(src,dst):
            processor.cancel()
            raise CancelledError('test interruption')
        with mock.patch.object(processor,'_copy_file',side_effect=interrupt):
            with self.assertRaises(CancelledError): processor.append(collection/'manifest.json',[second])
        self.assertEqual(old,(collection/'package.json').read_bytes())
        CollectionProcessor().resume(collection/'manifest.json')
        self.assertEqual(2,validate_collection(collection)['source_count'])

    def test_recover_after_pointer_commit_before_journal_write(self):
        _,package,_=self.source_package()
        collection=CollectionProcessor().create(package,output_root=self.root/'collections')
        state=json.loads((collection/'manifest.json').read_text(encoding='utf-8'))
        state['sources']=[]
        state['revision']=0
        state['operations'][0]['status']='pending'
        (collection/'manifest.json').write_text(json.dumps(state),encoding='utf-8')
        CollectionProcessor().resume(collection/'manifest.json')
        self.assertEqual(1,validate_collection(collection)['revision'])

    def test_macro_and_unsafe_archive_rejected(self):
        path=fixture(self.root/'macro.pptm')
        with zipfile.ZipFile(path,'a') as z: z.writestr('ppt/vbaProject.bin',b'not executed')
        with self.assertRaises(ValueError): preflight_for_render(path)
        path=fixture(self.root/'unsafe.pptx')
        with zipfile.ZipFile(path,'a') as z: z.writestr('../outside',b'bad')
        with self.assertRaises(ValueError): preflight_for_render(path)

    def test_changed_source_and_external_reference_rejected(self):
        _,package,_=self.source_package()
        (package/'source/original.pptx').write_bytes(b'changed')
        with self.assertRaises(ValueError): CollectionProcessor().create(package,output_root=self.root/'collections')

    def test_existing_book_package_can_merge_without_rewriting_ids(self):
        pdf=self.root/'book.pdf'
        with fitz.open() as doc:
            doc.new_page(width=300,height=300).insert_text((40,80),'Book definition')
            doc.save(pdf)
        export=self.root/'export'
        export.mkdir()
        middle=export/'middle_json.json'
        middle.write_text(json.dumps({'schema':'docvortex.middle','pages':[{'page_idx':0,'blocks':[
            {'type':'text','bbox':[.1,.1,.8,.4],'content':[{'type':'text','content':'Book definition'}]}]}]}),encoding='utf-8')
        book=self.root/'book_package'
        build_ai_package(pdf,middle,export,book,_sha256(pdf))
        before=(book/'elements.jsonl').read_bytes()
        collection=CollectionProcessor().create(book,output_root=self.root/'collections')
        source,ppt,_=self.source_package()
        CollectionProcessor().append(collection/'manifest.json',[ppt/'index.json'])
        pointer=json.loads((collection/'package.json').read_text(encoding='utf-8'))
        records=[json.loads(x) for x in (collection/pointer['elements']).read_text(encoding='utf-8').splitlines()]
        self.assertEqual('BOOK001-P0001-E0001',records[0]['id'])
        self.assertEqual('PPT001-S0001-E0001',records[1]['id'])
        self.assertEqual(before,(book/'elements.jsonl').read_bytes())
        self.assertEqual(before,(collection/'sources/BOOK001/elements.jsonl').read_bytes())
        self.assertTrue(validate_collection(collection)['passed'])

    def test_group_transform_preserves_parent_and_children(self):
        source=fixture(self.root/'group.pptx')
        # Replace shape tree with a group wrapping existing text to verify coordinates.
        with zipfile.ZipFile(source) as z: parts={n:z.read(n) for n in z.namelist()}
        import xml.etree.ElementTree as ET
        tree=ET.fromstring(parts['ppt/slides/slide1.xml'])
        ns={'p':P,'a':A}
        container=tree.find('p:cSld/p:spTree',ns)
        shape=container.find('p:sp',ns)
        container.remove(shape)
        group=ET.fromstring(f'<p:grpSp xmlns:p="{P}" xmlns:a="{A}"><p:nvGrpSpPr><p:cNvPr id="10" name="Group"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="100" y="100"/><a:ext cx="500" cy="375"/><a:chOff x="0" y="0"/><a:chExt cx="1000" cy="750"/></a:xfrm></p:grpSpPr></p:grpSp>')
        group.append(shape)
        container.append(group)
        parts['ppt/slides/slide1.xml']=ET.tostring(tree)
        with zipfile.ZipFile(source,'w') as z:
            for name,data in parts.items(): z.writestr(name,data)
        result=PresentationProcessor().process(source,self.root/'jobs')
        records=[json.loads(x) for x in (result.output_dir/'ai_package/elements.jsonl').read_text(encoding='utf-8').splitlines()]
        group_rec=next(r for r in records if r['type']=='group')
        child=next(r for r in records if r.get('parent_id')==group_rec['id'])
        self.assertAlmostEqual(.15,child['bbox'][0])
        self.assertTrue(validate_presentation(result.output_dir/'ai_package')['passed'])


if __name__=='__main__': unittest.main()
