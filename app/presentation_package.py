# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence-first presentation extraction. No summarization or semantic deduplication."""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from uuid import uuid4
from pathlib import Path

from PIL import Image
from ai_package import _commit_output
from record_io import json_rows, write_table
from pipeline import BookProcessor, CancelledError, ProcessResult, _atomic_json, _locked_job, _safe_name, _sha256

PRESENTATION_EXTENSIONS = {'.ppt', '.pptx', '.pps', '.ppsx', '.pot', '.potx', '.pptm', '.ppsm', '.potm'}
NS = {'p':'http://schemas.openxmlformats.org/presentationml/2006/main',
      'a':'http://schemas.openxmlformats.org/drawingml/2006/main',
      'r':'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
REL_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'


def _xml(data):
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('XML含外部实体/DTD，已拒绝解析')
    for old,new in ((b'http://purl.oclc.org/ooxml/presentationml/main',NS['p'].encode()),
                    (b'http://purl.oclc.org/ooxml/drawingml/main',NS['a'].encode()),
                    (b'http://purl.oclc.org/ooxml/officeDocument/relationships',NS['r'].encode())):
        data=data.replace(old,new)
    return ET.fromstring(data)


def is_ooxml(path):
    # Legacy .ppt can contain a trailing ZIP (embedded OOXML); is_zipfile alone
    # incorrectly classifies that binary presentation as an OOXML presentation.
    with Path(path).open('rb') as f:
        if f.read(4)!=b'PK\x03\x04': return False
    if not zipfile.is_zipfile(path): return False
    with zipfile.ZipFile(path) as z: return 'ppt/presentation.xml' in z.namelist()


def _zip_guard(z):
    if sum(i.file_size for i in z.infolist()) > 8 * 1024**3:
        raise ValueError('课件展开后超过8GiB，需单独处理')
    for i in z.infolist():
        if i.filename.replace('\\','/').startswith('/') or ':' in i.filename or '..' in i.filename.replace('\\', '/').split('/'):
            raise ValueError('课件内部路径不安全')


def _relationships(z, part):
    rel = posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part)+'.rels')
    if rel not in z.namelist():
        return {}
    result={}
    for n in _xml(z.read(rel)):
        external=n.get('TargetMode')=='External'
        target=n.get('Target','')
        if not external:
            target=target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join(posixpath.dirname(part),target))
        result[n.get('Id')]={'type':n.get('Type',''),'external':external,'target':target}
    return result


def _paragraph_text(node):
    result=[]
    for p in node.findall('.//a:p', NS):
        parts=[]
        for n in p.iter():
            if n.tag == '{'+NS['a']+'}t': parts.append(n.text or '')
            elif n.tag == '{'+NS['a']+'}br': parts.append('\n')
            elif n.tag == '{'+NS['a']+'}tab': parts.append('\t')
        result.append(''.join(parts))
    return '\n'.join(result)


def preflight_for_render(path):
    """Fail closed on macros/encryption; no shell or embedded object execution."""
    if is_ooxml(path):
        with zipfile.ZipFile(path) as z:
            _zip_guard(z)
            if any('vbaproject' in n.lower() or 'vba' in n.lower().split('/') for n in z.namelist()):
                raise ValueError('课件含宏：原件可保留，但本版不自动打开执行。请另存为无宏PPTX后导入。')
            for name in z.namelist():
                if name.endswith('.rels'):
                    for rel in _xml(z.read(name)):
                        if 'vba' in rel.get('Type','').lower():
                            raise ValueError('发现宏关系，已停止自动转换')
                        if (rel.get('TargetMode', '').lower() == 'external'
                                and not rel.get('Type', '').lower().endswith('/hyperlink')):
                            raise ValueError('课件引用外部素材，请先嵌入素材或导出 PDF。')
        return
    import olefile
    from oletools.olevba import VBA_Parser
    if not olefile.isOleFile(str(path)):
        raise ValueError('不是可识别的PowerPoint文件；不支持伪造后缀或损坏文件')
    with olefile.OleFileIO(str(path)) as ole:
        streams=ole.listdir()
        if any(any('encrypt' in p.lower() or 'vba' in p.lower() for p in parts) for parts in streams):
            raise ValueError('旧课件含宏或加密流，已停止；请另存为无宏PPTX')
        if not ole.exists('PowerPoint Document'):
            raise ValueError('未发现PowerPoint二进制正文，不能安全转换')
    parser=VBA_Parser(str(path))
    try:
        if parser.detect_vba_macros():
            raise ValueError('旧课件含VBA宏，已停止；请另存为无宏PPTX')
    finally:
        parser.close()


def render_presentation(source, conversion_dir, processor):
    preflight_for_render(source)
    conversion_dir.mkdir(parents=True, exist_ok=True)
    cancel_path=conversion_dir/'cancel.request'
    cancel_path.unlink(missing_ok=True)
    report_path=conversion_dir/'conversion.json'
    if report_path.exists() and (conversion_dir/'converted.pptx').is_file():
        info=json.loads(report_path.read_text(encoding='utf-8-sig'))
        try:
            for n in range(1, info['slide_count']+1):
                with Image.open(conversion_dir/f'slide_{n:04d}.png') as image: image.verify()
            return conversion_dir/'converted.pptx', info
        except (OSError, ValueError):
            pass
    for preview in conversion_dir.glob('slide_*.png'):
        try:
            with Image.open(preview) as image: image.verify()
        except Exception:
            preview.rename(preview.with_name(preview.name+f'.damaged_{time.time_ns()}'))
    from portable_runtime import runtime_command
    cmd = runtime_command("appenv", "--slides", str(source), str(conversion_dir), str(cancel_path))
    started=time.monotonic()
    log_path=conversion_dir/'conversion.log'
    with log_path.open('w', encoding='utf-8') as log:
        proc=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        last=0
        cancelled_at=None
        last_activity=started
        last_preview_count=0
        while proc.poll() is None:
            if processor.cancel_event.is_set() and cancelled_at is None:
                cancel_path.touch()
                cancelled_at=time.monotonic()
            if cancelled_at is not None and time.monotonic()-cancelled_at>30:
                proc.terminate()
                proc.wait(timeout=15)
                raise CancelledError('课件转换已停止，检查点保留；若办公程序仍忙，请关闭本次转换文档后续跑。')
            preview_count=len(list(conversion_dir.glob('slide_*.png')))
            if preview_count!=last_preview_count:
                last_activity=time.monotonic()
                last_preview_count=preview_count
            if time.monotonic()-last_activity>180:
                proc.terminate()
                proc.wait(timeout=15)
                raise RuntimeError('课件转换连续3分钟未新增预览，已停止等待；不强制关闭用户办公程序。请关闭本次转换文档并查看conversion.log后续跑。')
            if time.monotonic()-last>=5:
                previews=len(list(conversion_dir.glob('slide_*.png')))
                processor._report(f'课件转换｜已导出 {previews} 页预览｜运行 {int(time.monotonic()-started)} 秒', .15)
                last=time.monotonic()
            time.sleep(.2)
    processor._check_cancelled()
    if proc.returncode or not report_path.exists():
        detail=log_path.read_text(encoding='utf-8',errors='replace')[-1500:]
        raise RuntimeError('本地PowerPoint/WPS兼容转换失败，请关闭打开的演示文稿后重试。\n'+detail)
    return conversion_dir/'converted.pptx', json.loads(report_path.read_text(encoding='utf-8-sig'))


def extract_ooxml(path, root, previews, processor):
    """Preserve slide-order XML, assets, group structure, notes, tables and visual crops."""
    records=[]
    warnings=['整页PNG是静态渲染；动画时序、音视频播放和交互未展开，原课件是最终证据。',
              '图片内部文字未自动OCR；AI需结合整页和图片阅读，不能只读TXT。',
              '母版/版式继承元素未逐页独立展开，保留在原XML、资源目录及整页预览中。']
    for directory in ('assets','metadata','source/pages','pages','crops','tables','text'):
        (root/directory).mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(path) as z:
        _zip_guard(z)
        presentation=_xml(z.read('ppt/presentation.xml'))
        size=presentation.find('p:sldSz',NS)
        width,height=float(size.get('cx')),float(size.get('cy'))
        rels=_relationships(z,'ppt/presentation.xml')
        slides=[rels[n.get('{'+NS['r']+'}id')]['target'] for n in presentation.findall('p:sldIdLst/p:sldId',NS)]
        if not slides: raise ValueError('课件没有幻灯片')
        # Preserve all package parts, even unsupported charts/media/OLE and master artwork.
        assets={}
        for entry in z.infolist():
            processor._check_cancelled()
            if entry.is_dir(): continue
            data=z.read(entry.filename)
            if entry.filename.endswith(('.xml','.rels')) or entry.filename=='[Content_Types].xml':
                target=root/'metadata/ooxml'/entry.filename
            else:
                target=root/'assets/ooxml'/entry.filename
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
            assets[entry.filename]=target.relative_to(root).as_posix()
        resource_catalog=[{'id':f'R{number:05d}','ooxml_part':name,'path':assets[name],
                           'kind':'image' if Path(name).suffix.lower() in {'.png','.jpg','.jpeg','.gif','.bmp','.emf','.wmf','.svg','.tif','.tiff'} else 'package_part'}
                          for number,name in enumerate(sorted(assets),1)]
        _atomic_json(root/'metadata/resource_catalog.json',resource_catalog)
        for number, part in enumerate(slides,1):
            processor._check_cancelled()
            preview=previews/f'slide_{number:04d}.png'
            with Image.open(preview) as img:
                img.load()
                img=img.convert('RGB')
                img.save(root/'source/pages'/f'slide_{number:04d}.png')
                tree=_xml(z.read(part))
                relations=_relationships(z,part)
                page_records=[]
                def visit(container, transform=(1,1,0,0), parent=None, parent_hidden=False):
                    sx,sy,tx,ty=transform
                    for node in container:
                        kind=node.tag.rsplit('}',1)[-1]
                        if kind not in {'sp','pic','graphicFrame','grpSp','cxnSp'}: continue
                        props = node.find('./*/p:cNvPr', NS)
                        hidden = parent_hidden or (props is not None and
                                  props.get('hidden', '0').strip().lower() in {'1', 'true', 'on'})
                        xfrm=node.find('p:grpSpPr/a:xfrm',NS) if kind=='grpSp' else node.find('p:spPr/a:xfrm',NS)
                        if kind=='graphicFrame': xfrm=node.find('p:xfrm',NS)
                        off=xfrm.find('a:off',NS) if xfrm is not None else None
                        ext=xfrm.find('a:ext',NS) if xfrm is not None else None
                        bbox=None
                        if off is not None and ext is not None:
                            x,y=float(off.get('x')),float(off.get('y'))
                            w,h=float(ext.get('cx')),float(ext.get('cy'))
                            x0,y0,x1,y1=(sx*x+tx)/width,(sy*y+ty)/height,(sx*(x+w)+tx)/width,(sy*(y+h)+ty)/height
                            if max(0,x0)<min(1,x1) and max(0,y0)<min(1,y1):
                                bbox=[max(0,x0),max(0,y0),min(1,x1),min(1,y1)]
                        ident=f'S{number:04d}-E{len(page_records)+1:04d}'
                        text=_paragraph_text(node) if kind!='grpSp' else ''
                        element_type='image' if kind=='pic' else 'group' if kind=='grpSp' else 'text' if text else 'shape'
                        table=node.find('.//a:tbl',NS) if kind == 'graphicFrame' else None
                        if table is not None: element_type='table'
                        if node.find('.//{http://schemas.openxmlformats.org/drawingml/2006/chart}chart') is not None: element_type='chart'
                        if any(n.tag.endswith('}oMath') for n in node.iter()): element_type='equation'
                        rec={'id':ident,'page':number,'slide':number,'type':element_type,'text':text,
                             'order':len(page_records)+1,'hidden':hidden,
                             'bbox':bbox,'parent_id':parent,'source_xml_part':part,
                             'source_block':{'ooxml':ET.tostring(node,encoding='unicode')},'asset_paths':[]}
                        for n in node.iter():
                            for key,value in n.attrib.items():
                                if key.startswith('{'+NS['r']+'}') and value in relations:
                                    rel=relations[value]
                                    if rel['external']:
                                        rec.setdefault('external_references',[]).append(rel)
                                    elif rel['target'] in assets:
                                        asset=assets[rel['target']]
                                        if asset not in rec['asset_paths']: rec['asset_paths'].append(asset)
                        if bbox:
                            pixel=(int(bbox[0]*img.width),int(bbox[1]*img.height),min(img.width,max(int(bbox[2]*img.width),int(bbox[0]*img.width)+1)),min(img.height,max(int(bbox[3]*img.height),int(bbox[1]*img.height)+1)))
                            crop=f'crops/{ident}.png'
                            img.crop(pixel).save(root/crop)
                            rec['crop_path']=crop
                        else:
                            rec['preview_path']=f'source/pages/slide_{number:04d}.png'
                        if table is not None:
                            rows=[[_paragraph_text(cell) for cell in row.findall('a:tc',NS)] for row in table.findall('a:tr',NS)]
                            csv_path=f'tables/{ident}.csv'
                            write_table(root/csv_path, rows)
                            rec['table_rows']=rows
                            rec['table_path']=csv_path
                        if xfrm is not None and (xfrm.get('rot') or xfrm.get('flipH') or xfrm.get('flipV')):
                            rec['geometry_warning']='旋转/翻转的框为近似，准确外观请看整页'
                        page_records.append(rec)
                        if kind=='grpSp':
                            child_off=xfrm.find('a:chOff',NS) if xfrm is not None else None
                            child_ext=xfrm.find('a:chExt',NS) if xfrm is not None else None
                            child_transform=transform
                            if off is not None and ext is not None and child_off is not None and child_ext is not None:
                                csx=float(ext.get('cx'))/max(float(child_ext.get('cx')),1)
                                csy=float(ext.get('cy'))/max(float(child_ext.get('cy')),1)
                                child_transform=(sx*csx,sy*csy,tx+sx*(float(off.get('x'))-csx*float(child_off.get('x'))),ty+sy*(float(off.get('y'))-csy*float(child_off.get('y'))))
                            visit(node,child_transform,ident,hidden)
                visit(tree.find('p:cSld/p:spTree',NS))
                for rel in relations.values():
                    if rel['type'].endswith('/notesSlide') and not rel['external']:
                        notes=_xml(z.read(rel['target']))
                        for node in notes.findall('.//p:sp',NS):
                            placeholder=node.find('p:nvSpPr/p:nvPr/p:ph',NS)
                            if placeholder is not None and placeholder.get('type') in {'sldImg','sldNum','dt','hdr','ftr'}: continue
                            text=_paragraph_text(node)
                            if text:
                                page_records.append({'id':f'S{number:04d}-E{len(page_records)+1:04d}',
                                    'page':number,'slide':number,'order':len(page_records)+1,
                                    'type':'speaker_note','text':text,'bbox':None,
                                    'source_xml_part':rel['target'],'source_block':{'ooxml':ET.tostring(node,encoding='unicode')}})
                if tree.find('p:timing',NS) is not None: warnings.append(f'第{number}页含动画，未展开动画帧')
                if any(record.get("hidden") for record in page_records):
                    warnings.append(f'第{number}页含隐藏形状，已保留并标记，摘选时默认跳过')
                if tree.get('show', '1').lower() in {'0', 'off', 'false'}:
                    for record in page_records:
                        record['slide_hidden'] = True
                    warnings.append(f'第{number}页是隐藏幻灯片，已保留并标记')
                if any(r.get('external_references') for r in page_records): warnings.append(f'第{number}页含外部引用，未下载外部内容')
                md=[f'# 第 {number} 张幻灯片',f'![整页预览](../source/pages/slide_{number:04d}.png)']
                for rec in page_records:
                    md.extend([f"## {rec['id']} · {rec['type']}",rec['text']])
                    if rec.get('crop_path'): md.append(f"![元素](../{rec['crop_path']})")
                    for asset in rec.get('asset_paths',[]): md.append(f'[原生素材](../{asset})')
                (root/'pages'/f'slide_{number:04d}.md').write_text('\n\n'.join(md),encoding='utf-8')
                records.extend(page_records)
            processor._report(f'课件提取｜第 {number}/{len(slides)} 页｜累计 {len(records)} 个元素',.20+.70*number/len(slides))
    (root/'elements.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in records),encoding='utf-8')
    (root/'text/full_text.txt').write_text('\n\n'.join(r['id']+'\n'+r['text'] for r in records if r['text']),encoding='utf-8')
    return records, list(dict.fromkeys(warnings)), len(slides)


def validate_presentation(root):
    root=Path(root).resolve()
    index=json.loads((root/'index.json').read_text(encoding='utf-8'))
    records=list(json_rows(root/'elements.jsonl'))
    errors=[]
    def check(path):
        p=(root/path).resolve()
        if not p.is_relative_to(root) or not p.is_file(): errors.append('缺失或越界：'+path)
    for p in index['files'].values(): check(p)
    resources=root/'metadata/resource_catalog.json'
    if resources.is_file():
        for resource in json.loads(resources.read_text(encoding='utf-8')): check(resource['path'])
    ids={r['id'] for r in records}
    if len(ids)!=len(records) or len(records)!=index['element_count']: errors.append('元素编号/数量不正确')
    for rec in records:
        if rec.get('parent_id') and rec['parent_id'] not in ids: errors.append('分组父编号缺失')
        for key in ('crop_path','table_path','preview_path'):
            if rec.get(key): check(rec[key])
        for asset in rec.get('asset_paths',[]): check(asset)
    for n in range(1,index['page_count']+1):
        check(f'pages/slide_{n:04d}.md')
        check(f'source/pages/slide_{n:04d}.png')
        try:
            with Image.open(root/f'source/pages/slide_{n:04d}.png') as img: img.verify()
        except Exception: errors.append(f'第{n}页预览损坏')
    source=root/index['files']['original']
    if source.is_file() and _sha256(source)!=index['source_sha256']: errors.append('原课件哈希不一致')
    return {'passed':not errors,'errors':errors,'element_count':len(records)}


class PresentationProcessor(BookProcessor):
    def process(self, source, output_root, options=None):
        source=Path(source).resolve()
        if not source.is_file() or source.suffix.lower() not in PRESENTATION_EXTENSIONS:
            raise ValueError('请选择支持的PowerPoint课件文件')
        job=Path(output_root).resolve()/f'{_safe_name(source.stem)[:32]}_{uuid4().hex[:10]}'
        (job/'source').mkdir(parents=True)
        archive=job/'source'/('original'+source.suffix.lower())
        shutil.copy2(source,archive)
        manifest={'schema_version':1,'kind':'presentation','status':'processing','source':{
            'original_path':str(source),'archived_path':archive.relative_to(job).as_posix(),
            'sha256':_sha256(archive),'bytes':archive.stat().st_size},'warnings':[]}
        _atomic_json(job/'manifest.json',manifest)
        self._report(f'课件任务目录（续跑清单在此）：{job}',.01)
        return self.resume(job/'manifest.json')

    @_locked_job
    def resume(self, manifest_path):
        self._last_progress=0
        manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        if manifest.get('kind')!='presentation': raise ValueError('不是课件任务')
        job=manifest_path.parent
        source=(job/manifest['source']['archived_path']).resolve()
        if not source.is_relative_to(job) or _sha256(source)!=manifest['source']['sha256']:
            raise ValueError('原课件路径或哈希不一致')
        manifest['status']='processing'
        _atomic_json(manifest_path,manifest)
        try:
            self._check_cancelled()
            self._report('课件预检｜校验原件、宏与加密状态',.02)
            converted,info=render_presentation(source,job/'conversion',self)
            staging=job/'.ai_package.building'
            staging.mkdir(exist_ok=True)
            (staging/'source').mkdir(exist_ok=True)
            archived_name='source/'+source.name
            shutil.copy2(source,staging/archived_name)
            native=source if is_ooxml(source) else converted
            records,warnings,count=extract_ooxml(native,staging,job/'conversion',self)
            if count!=info['slide_count']: raise ValueError('转换前后幻灯片数量不一致')
            index={'schema_version':1,'kind':'presentation','page_count':count,'element_count':len(records),
                   'source_sha256':manifest['source']['sha256'],'source_title':Path(manifest['source']['original_path']).stem,
                   'conversion':info,'warnings':warnings,
                   'files':{'original':archived_name,'elements':'elements.jsonl','text':'text/full_text.txt',
                            'resource_catalog':'metadata/resource_catalog.json'},
                   'note':'原课件保留；转换后的XML与静态预览可能存在字体/兼容差异；无语义删重。'}
            _atomic_json(staging/'index.json',index)
            (staging/'README.md').write_text('# 课件证据资料包\n\n从index.json开始；elements.jsonl含页码、元素编号、原生文字、表格、图片素材和讲者备注。\n'
                '整页source/pages保留静态布局，crops是元素框裁切，assets包含原生图片及媒体/嵌入对象，仅保存不执行。\n'
                'metadata/ooxml保留结构，包括图表/公式/组合图形。图片内文字请结合图片阅读，不以TXT代替看图。\n'
                '原课件是最终证据；动画、交互、音视频播放未展开。编号必须结合资料来源编号引用。\n',encoding='utf-8')
            integrity=validate_presentation(staging)
            _atomic_json(staging/'integrity_report.json',integrity)
            if not integrity['passed']: raise ValueError(';'.join(integrity['errors'][:5]))
            self._check_cancelled()
            _commit_output(staging,job/'ai_package')
            manifest.update(page_count=count,warnings=warnings,status='completed_with_warnings',
                            ai_package={'status':'completed','path':'ai_package','element_count':len(records),'integrity_passed':True})
            _atomic_json(manifest_path,manifest)
            self._report(f'课件完成｜{count}页、{len(records)}个元素｜静态证据和原件均已保留',1)
            return ProcessResult(job,manifest_path,count,manifest['status'])
        except Exception as exc:
            manifest.update(status='cancelled' if isinstance(exc,CancelledError) else 'failed',error=str(exc))
            _atomic_json(manifest_path,manifest)
            raise
