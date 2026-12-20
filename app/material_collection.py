# SPDX-License-Identifier: AGPL-3.0-only
"""Append-only multi-source packages; content remains in immutable source packages."""
from __future__ import annotations

import json
import os
import shutil
import time
from uuid import uuid4
import re
from pathlib import Path

from ai_package import validate_package
from record_io import checked_view, json_rows
from config import PROJECT_ROOT
from pipeline import BookProcessor, CancelledError, ProcessOptions, _atomic_json, _locked_job, _safe_name, _sha256
from presentation_package import PRESENTATION_EXTENSIONS, PresentationProcessor, validate_presentation

COLLECTION_ROOT=PROJECT_ROOT/'data'/'collections'


def safe_path(root, relative):
    root=Path(root).resolve()
    if not isinstance(relative,str) or not relative: raise ValueError('资料路径为空')
    target=(root/relative).resolve()
    if not target.is_relative_to(root): raise ValueError('资料路径越界：'+relative)
    return target


def package_root(path):
    path=Path(path).resolve()
    if path.is_file(): path=path.parent
    if (path/'index.json').is_file(): return path
    if (path/'ai_package/index.json').is_file(): return path/'ai_package'
    raise ValueError('请选择已有AI资料包目录，或其中的index.json')


def validate_source(root):
    if (root.parent / ".review-pending").exists():
        raise ValueError("复核尚未提交，请先打开复核窗口恢复后再追加。")
    index=json.loads((root/'index.json').read_text(encoding='utf-8'))
    result=validate_presentation(root) if index.get('kind')=='presentation' else validate_package(root)
    if not result['passed']: raise ValueError('来源包不完整：'+';'.join(result['errors'][:5]))
    original=index['files'].get('original') or index['files'].get('original_pdf')
    if not original or _sha256(safe_path(root,original))!=index.get('source_sha256'):
        raise ValueError('来源包原件哈希不一致，不能合并')
    return index


def _source_rows(root, source):
    folder = safe_path(root, source["path"])
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    prefix = source["id"] + "-"
    for rec in checked_view(folder, index):
        rec["local_id"] = rec["id"]
        rec["id"] = prefix + rec["id"]
        rec["source_id"] = source["id"]
        rec["source_package"] = source["path"]
        rec["source_block_path_base"] = source["path"]
        if rec.get("parent_id"):
            rec["parent_id"] = prefix + rec["parent_id"]
        for key in ("crop_path", "mineru_asset_path", "table_path", "preview_path"):
            if rec.get(key):
                rec[key] = source["path"] + "/" + rec[key].replace("\\", "/")
        if rec.get("asset_paths"):
            rec["asset_paths"] = [source["path"] + "/" + p for p in rec["asset_paths"]]
        yield rec


def validate_collection(root, pointer=None, cancel=None):
    """Validate an unpublished snapshot or, by default, the live one."""
    root = Path(root).resolve()
    if pointer is None:
        pointer = json.loads((root / "package.json").read_text(encoding="utf-8"))
    snapshot = safe_path(root, pointer["snapshot"])
    for key, filename in (("index", "index.json"), ("elements", "elements.jsonl"), ("catalog", "catalog.md")):
        target = safe_path(root, pointer[key])
        if target != snapshot / filename or not target.is_file():
            raise ValueError("集合索引指向了不同的快照或文件缺失")
    index = json.loads((snapshot / "index.json").read_text(encoding="utf-8"))
    if index["revision"] != pointer["revision"] or index["files"]["elements"] != pointer["elements"]:
        raise ValueError("集合版本指针不一致")
    sources = index["sources"]
    if len({s["id"] for s in sources}) != len(sources):
        raise ValueError("来源编号重复")
    count = 0
    stream = json_rows(snapshot / "elements.jsonl")
    ids = set()
    for source in sources:
        if cancel:
            cancel()
        actual = validate_source(safe_path(root, source["path"]))
        if (actual["source_sha256"] != source["sha256"]
                or actual["element_count"] != source["element_count"]
                or actual["page_count"] != source["page_count"]):
            raise ValueError("来源哈希、页数或元素数量变化")
        local_count = 0
        for expected in _source_rows(root, source):
            if cancel:
                cancel()
            rec = next(stream, None)
            if rec is None or rec != expected:
                raise ValueError("集合与来源元素不一致：" + expected["id"])
            if rec["id"] in ids:
                raise ValueError("跨文件元素编号重复")
            ids.add(rec["id"])
            for key in ("crop_path", "mineru_asset_path", "table_path", "preview_path"):
                if rec.get(key) and not safe_path(root, rec[key]).is_file():
                    raise ValueError("元素引用缺失")
            for asset in rec.get("asset_paths", []):
                if not safe_path(root, asset).is_file():
                    raise ValueError("元素素材缺失")
            local_count += 1
        if local_count != source["element_count"]:
            raise ValueError("集合来源的元素数量不一致：" + source["id"])
        count += local_count
    if (next(stream, None) is not None or count != index["element_count"]
            or sum(s["page_count"] for s in sources) != index["page_count"]):
        raise ValueError("集合元素数量或总页数不一致")
    return {"passed": True, "source_count": len(sources), "element_count": count, "revision": index["revision"]}


class CollectionProcessor(BookProcessor):
    def __init__(self,callback=None):
        super().__init__(callback)
        self.child=None
        self.offline_only = True
        self.run_mineru = False
        self.paddle_fallback = False
        self.extract_tables = True

    def cancel(self):
        super().cancel()
        if self.child: self.child.cancel()

    def create(self, base=None, files=(), output_root=None):
        if not base and not files: raise ValueError('请添加至少一份资料')
        title=package_root(base).parent.name if base else Path(files[0]).stem
        root=Path(output_root or COLLECTION_ROOT)/f'{_safe_name(title)[:16]}_集合_{uuid4().hex[:10]}'
        root.mkdir(parents=True)
        _atomic_json(root/'manifest.json',{'schema_version':1,'kind':'material_collection',
            'status':'pending','revision':0,'sources':[],'operations':[]})
        self._report(f'资料集合任务目录（续跑清单在此）：{root}',.01)
        return self.append(root/'manifest.json',files,base)

    @_locked_job
    def append(self, manifest_path, files=(), base=None):
        self._last_progress=0
        root=manifest_path.parent
        state=json.loads(manifest_path.read_text(encoding='utf-8'))
        self._report(f'正在更新资料集合：{root}',.01)
        if state.get('kind')!='material_collection': raise ValueError('请选择资料集合的manifest.json')
        if state.get('schema_version')!=1: raise ValueError('资料集合版本不受支持')
        for item in state.get('operations',[])+state.get('sources',[]):
            if not re.fullmatch(r'(?:BOOK|PDF|PPT)\d{3,}',item.get('id','')):
                raise ValueError('来源编号无效，已停止追加')
        # If a crash occurred after pointer commit but before journal update, recover from pointer.
        if (root/'package.json').exists():
            pointer=json.loads((root/'package.json').read_text(encoding='utf-8'))
            snapshot=json.loads((safe_path(root,pointer['snapshot'])/'index.json').read_text(encoding='utf-8'))
            state['sources']=snapshot['sources']
            state['revision']=snapshot['revision']
            for operation in state['operations']:
                if any(s['id']==operation['id'] for s in state['sources']): operation['status']='committed'
        active=[op for op in state['operations'] if op['status'] not in {'committed','duplicate'}]
        if active and (files or base): raise ValueError('存在未完成追加，请先使用“继续中断任务”，避免混接新批次')
        # A queued file may not have a child manifest yet. Keep the original
        # extraction mode while always honoring the current download choice.
        saved = state.get("settings", {}) if active else {}
        settings = {"offline_only": self.offline_only}
        for key in ("run_mineru", "paddle_fallback", "extract_tables"):
            setting = saved.get(key, getattr(self, key))
            if type(setting) is not bool:
                raise ValueError("集合解析选项无效：" + key)
            settings[key] = setting
        state["settings"] = settings
        inputs=[]
        result = None
        if base: inputs.append(('package',str(package_root(base))))
        for file in files:
            file=Path(file).resolve()
            if file.is_file() and file.name.lower()=='index.json':
                inputs.append(('package',str(package_root(file))))
                continue
            if not file.is_file() or file.suffix.lower() not in PRESENTATION_EXTENSIONS|{'.pdf'}:
                raise ValueError('不支持的资料文件：'+str(file))
            inputs.append(('file',str(file)))
        try:
            for mode,path in inputs:
                self._check_cancelled()
                p=Path(path)
                if mode=='package':
                    info=validate_source(p)
                    digest=info['source_sha256']
                    kind='PPT' if info.get('kind')=='presentation' else 'BOOK'
                else:
                    digest=_sha256(p)
                    kind='PPT' if p.suffix.lower() in PRESENTATION_EXTENSIONS else 'PDF'
                # Exact file identity only, never semantic content deduplication.
                known=state['sources']+state['operations']
                if any(item.get('sha256')==digest for item in known):
                    self._report('相同原文件已加入或已排队，跳过重复导入：'+p.name,.03)
                    continue
                number=1+max([int(item['id'][len(kind):]) for item in known if item['id'].startswith(kind)] or [0])
                ident=f'{kind}{number:03d}'
                state['operations'].append({'id':ident,'mode':mode,'input':path,'sha256':digest,
                    'kind':kind,'title':p.stem if mode=='file' else p.parent.name,'status':'pending'})
                _atomic_json(manifest_path,state)
            state['status']='processing'
            _atomic_json(manifest_path,state)
            for operation in state['operations']:
                self._check_cancelled()
                if operation['status'] in {'committed','duplicate'}: continue
                self._report('追加资料｜'+operation['id']+'｜'+operation['title'],.05)
                source_folder=root/'sources'/operation['id']
                source_folder.parent.mkdir(exist_ok=True)
                if source_folder.exists() and operation['mode']=='file' and operation['kind']!='PPT':
                    jobs=list((root/'work'/operation['id']).glob('*/manifest.json'))
                    checkpoint=safe_path(root,operation['job_manifest']) if operation.get('job_manifest') else (jobs[0] if jobs else None)
                    if checkpoint:
                        prior=json.loads(checkpoint.read_text(encoding='utf-8'))
                        if prior.get('settings',{}).get('run_mineru',True) and prior.get('engines',{}).get('mineru')!='completed':
                            if validate_source(source_folder)['source_sha256']!=operation['sha256']:
                                raise ValueError('未提交的来源包哈希不一致')
                            # Only an uncommitted copy can move; published versions remain immutable.
                            os.replace(source_folder,source_folder.with_name('.'+operation['id']+'.previous_'+str(time.time_ns())))
                            self._report('未提交的备用来源已保留；优先返回主引擎重试。',.04)
                if not source_folder.exists():
                    input_path=Path(operation['input'])
                    if operation['mode']=='package':
                        origin=package_root(input_path)
                        if validate_source(origin)['source_sha256']!=operation['sha256']: raise ValueError('待追加来源包已变化')
                    else:
                        archive=root/'imports'/operation['id']/('original'+input_path.suffix.lower())
                        archive.parent.mkdir(parents=True,exist_ok=True)
                        if not archive.exists():
                            if not input_path.is_file() or _sha256(input_path)!=operation['sha256']:
                                raise ValueError('待追加原文件不存在或已变化：'+str(input_path))
                            temp=archive.with_suffix(archive.suffix+'.copying')
                            self._copy_file(input_path,temp)
                            os.replace(temp,archive)
                        if _sha256(archive)!=operation['sha256']: raise ValueError('追加原件归档损坏')
                        self.child=PresentationProcessor(self._child_report) if operation['kind']=='PPT' else BookProcessor(self._child_report)
                        self._check_cancelled()
                        job_manifest=safe_path(root,operation['job_manifest']) if operation.get('job_manifest') else None
                        if job_manifest is None:
                            # Discover a checkpoint created immediately before an interruption.
                            jobs=list((root/'work'/operation['id']).glob('*/manifest.json'))
                            if jobs: job_manifest=jobs[0]
                        if job_manifest:
                            old=json.loads(job_manifest.read_text(encoding='utf-8'))
                            if old.get('source',{}).get('sha256')!=operation['sha256']: raise ValueError('追加识别检查点来源不一致')
                            self.child.resume_offline_only = self.offline_only
                            primary_failed = operation['kind'] != 'PPT' and old.get('settings',{}).get('run_mineru',True) and old.get('engines',{}).get('mineru') != 'completed'
                            if old.get('ai_package',{}).get('status')!='completed' or primary_failed or old.get('status') in {'cancelled','failed','processing'}:
                                self.child.resume(job_manifest)
                        else:
                            options = ProcessOptions(native_package=not settings["run_mineru"], **settings)
                            result=self.child.process(archive,root/'work'/operation['id'],options)
                            job_manifest=result.manifest_path
                        operation['job_manifest']=job_manifest.relative_to(root).as_posix()
                        _atomic_json(manifest_path,state)
                        origin=job_manifest.parent/'ai_package'
                    incoming_index=validate_source(origin)
                    if incoming_index['source_sha256']!=operation['sha256']: raise ValueError('待提交资料哈希错误')
                    staging=root/'sources'/('.'+operation['id']+'.building')
                    staging.mkdir(exist_ok=True)
                    self._copy_package(origin,staging)
                    validate_source(staging)
                    self._check_cancelled()
                    os.replace(staging,source_folder)
                source_index=validate_source(source_folder)
                if source_index['source_sha256']!=operation['sha256']: raise ValueError('已归档来源与追加记录不一致')
                source={'id':operation['id'],'title':operation['title'],'kind':operation['kind'],
                        'sha256':operation['sha256'],'path':source_folder.relative_to(root).as_posix(),
                        'page_count':source_index['page_count'],'element_count':source_index['element_count'],
                        'warnings':source_index.get('warnings',source_index.get('review',{}).get('issues',[]))}
                candidate_sources=state['sources']+[source]
                result = self._publish(root,state['revision']+1,candidate_sources)
                state['sources']=candidate_sources
                state['revision']+=1
                operation['status']='committed'
                _atomic_json(manifest_path,state)
            if result is None:
                result = (validate_collection(root, cancel=self._check_cancelled) if state["sources"] else
                          {"source_count": 0, "revision": 0, "element_count": 0})
            state.pop("error", None)
            state['status']='completed'
            _atomic_json(manifest_path,state)
            self._report(f"资料集合完成｜{result['source_count']}份来源｜{result['element_count']}个元素｜版本{result['revision']}",1)
            return root
        except Exception as exc:
            state['status']='cancelled' if isinstance(exc,CancelledError) else 'failed'
            state['error']=str(exc)
            _atomic_json(manifest_path,state)
            raise
        finally:
            self.child=None

    def resume(self,manifest_path):
        return self.append(manifest_path)

    def _child_report(self,message,value):
        self._check_cancelled()
        self.callback(message,value)

    def _copy_file(self,source,target):
        with source.open('rb') as src,target.open('wb') as dst:
            while chunk:=src.read(4*1024**2):
                self._check_cancelled()
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())

    def _copy_package(self,source,dest):
        for directory in source.rglob('*'):
            if directory.is_dir():
                if directory.is_symlink() or not directory.resolve().is_relative_to(source.resolve()):
                    raise ValueError('来源包含外部目录链接，已停止')
                (dest/directory.relative_to(source)).mkdir(parents=True,exist_ok=True)
        files=[p for p in source.rglob('*') if p.is_file()]
        for n,p in enumerate(files,1):
            self._check_cancelled()
            if p.is_symlink() or not p.resolve().is_relative_to(source.resolve()): raise ValueError('来源包含外部链接，已停止')
            relative=p.relative_to(source)
            target=dest/relative
            if not target.resolve().is_relative_to(dest.resolve()): raise ValueError('归档目标包含越界链接')
            target.parent.mkdir(parents=True,exist_ok=True)
            # Resume only byte-identical files; never trust a partial copy based on existence.
            if not target.exists() or target.stat().st_size!=p.stat().st_size or _sha256(target)!=_sha256(p):
                temp=target.with_name(target.name+'.copying')
                self._copy_file(p,temp)
                os.replace(temp,target)
            if n==1 or n%100==0 or n==len(files):
                self.callback(f'资料归档｜已核对 {n}/{len(files)} 个文件',.70+.20*n/max(len(files),1))

    def _publish(self,root,revision,sources):
        versions=root/'versions'
        versions.mkdir(exist_ok=True)
        # Unique snapshot directory: earlier snapshots are never overwritten.
        snapshot=versions/f'v{revision:04d}_{time.time_ns()}'
        snapshot.mkdir()
        total=0
        with (snapshot/'elements.jsonl').open('w',encoding='utf-8') as stream:
            for source in sources:
                for rec in _source_rows(root, source):
                    self._check_cancelled()
                    stream.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    total += 1
        index={'schema_version':1,'kind':'material_collection','revision':revision,'sources':sources,
               'element_count':total,'page_count':sum(s['page_count'] for s in sources),
               'files':{'elements':(snapshot/'elements.jsonl').relative_to(root).as_posix()},
               'policy':'原文原图保留；只跳过字节相同的重复原件；不进行语义删重或知识融合。'}
        _atomic_json(snapshot/'index.json',index)
        catalog=['# 资料来源目录','']
        for s in sources:
            catalog.append(f"- {s['id']} · {s['title']} · {s['page_count']}页 · {s['element_count']}元素 · [来源包](../../{s['path']}/README.md)")
        (snapshot/'catalog.md').write_text('\n'.join(catalog),encoding='utf-8')
        pointer = {"schema_version": 1, "kind": "material_collection", "revision": revision,
                   "snapshot": snapshot.relative_to(root).as_posix(),
                   "index": (snapshot / "index.json").relative_to(root).as_posix(),
                   "elements": index["files"]["elements"],
                   "catalog": (snapshot / "catalog.md").relative_to(root).as_posix()}
        result = validate_collection(root, pointer, self._check_cancelled)
        (root/'README.md').write_text('# 教材与课件统一资料包\n\n先读取package.json，再读取它指定的最新版index和elements。\n'
            'sources下每份资料独立保留；BOOK/PDF/PPT来源编号与原页/元素编号组成唯一引用。\n'
            '例如BOOK001-P0030-E0013、PPT001-S0030-E0013。旧来源内部编号不变，后续追加不改变已有全局编号。\n'
            '扁平索引的crop/asset路径相对于集合根目录；source_block里的内部路径以source_block_path_base为基准。\n'
            'AI负责判断教材与课件重叠、补充、冲突；软件不删除相似知识，不把课件内容自动判为考试重点。\n'
            'versions保留历史索引；旧版引用仍有效。manifest/imports/work为续跑记录，不是AI阅读入口。\n'
            '整个目录可搬走，不依赖旧书任务目录；复制来源会额外占空间，历史版本不重复复制已提交来源。\n',encoding='utf-8')
        self._check_cancelled()
        _atomic_json(root / "package.json", pointer)
        return result
