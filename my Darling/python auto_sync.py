#!/usr/bin/env python3
"""
Ren'Py项目自动同步脚本
功能：监控项目文件夹变化，自动git add/commit/push
使用方法：在项目根目录运行 python auto_sync.py
"""

import os
import sys
import time
import json
import hashlib
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, Set
import threading
from queue import Queue
import logging

# ========== 配置区域 ==========
# 你的项目根目录（如果脚本放在项目内，可以保持默认）
PROJECT_ROOT = Path(__file__).parent.absolute()

# 要监控的文件夹和文件类型（只监控.rpy和.rpyc文件）
MONITOR_DIRS = ["game"]  # Ren'Py项目的主要代码目录
INCLUDE_EXTENSIONS = {'.rpy', '.rpyc', '.rpa', '.txt', '.json', '.toml', '.yaml', '.yml'}
EXCLUDE_DIRS = {'__pycache__', '.git', '.renpy', 'cache', 'tmp', 'log', 'logs'}

# 轮询间隔（秒）
POLL_INTERVAL = 5  # 每5秒检查一次

# Git配置
GIT_PATH = "git"  # 如果git不在PATH中，可以写完整路径如 "C:\\Program Files\\Git\\bin\\git.exe"
GIT_BRANCH = "main"  # 你的分支名
AUTO_STASH = True  # 是否自动stash未提交的修改
# ==============================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('auto_sync.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

class FileMonitor:
    def __init__(self, root_path: Path):
        self.root_path = root_path
        self.file_states: Dict[str, str] = {}  # 文件路径 -> 哈希值
        self.last_commit_time = time.time()
        self.changed_files = set()
        self.init_file_states()
        logger.info(f"开始监控目录: {root_path}")
        logger.info(f"监控文件类型: {INCLUDE_EXTENSIONS}")
        logger.info(f"排除目录: {EXCLUDE_DIRS}")
    
    def calculate_file_hash(self, filepath: Path) -> str:
        """计算文件的MD5哈希"""
        try:
            hasher = hashlib.md5()
            with open(filepath, 'rb') as f:
                buf = f.read(65536)
                while len(buf) > 0:
                    hasher.update(buf)
                    buf = f.read(65536)
            return hasher.hexdigest()
        except Exception as e:
            logger.warning(f"计算文件哈希失败 {filepath}: {e}")
            return ""
    
    def should_ignore(self, path: Path) -> bool:
        """判断是否应该忽略该路径"""
        # 排除特定目录
        for part in path.parts:
            if part in EXCLUDE_DIRS:
                return True
        
        # 只监控特定扩展名
        if path.suffix not in INCLUDE_EXTENSIONS:
            return True
            
        return False
    
    def init_file_states(self):
        """初始化文件状态"""
        self.file_states.clear()
        for monitor_dir in MONITOR_DIRS:
            dir_path = self.root_path / monitor_dir
            if not dir_path.exists():
                logger.warning(f"目录不存在: {dir_path}")
                continue
                
            for file_path in dir_path.rglob('*'):
                if file_path.is_file() and not self.should_ignore(file_path):
                    try:
                        file_hash = self.calculate_file_hash(file_path)
                        if file_hash:
                            rel_path = str(file_path.relative_to(self.root_path))
                            self.file_states[rel_path] = file_hash
                    except Exception as e:
                        logger.warning(f"初始化文件失败 {file_path}: {e}")
        
        logger.info(f"初始化完成，共监控 {len(self.file_states)} 个文件")
    
    def check_changes(self) -> Set[str]:
        """检查文件变化，返回变化的文件列表"""
        changed = set()
        
        for monitor_dir in MONITOR_DIRS:
            dir_path = self.root_path / monitor_dir
            if not dir_path.exists():
                continue
                
            for file_path in dir_path.rglob('*'):
                if file_path.is_file() and not self.should_ignore(file_path):
                    try:
                        rel_path = str(file_path.relative_to(self.root_path))
                        current_hash = self.calculate_file_hash(file_path)
                        
                        if not current_hash:
                            continue
                            
                        old_hash = self.file_states.get(rel_path)
                        
                        if old_hash is None:
                            # 新文件
                            logger.info(f"发现新文件: {rel_path}")
                            changed.add(rel_path)
                            self.file_states[rel_path] = current_hash
                        elif old_hash != current_hash:
                            # 文件被修改
                            logger.info(f"文件被修改: {rel_path}")
                            changed.add(rel_path)
                            self.file_states[rel_path] = current_hash
                    except Exception as e:
                        logger.warning(f"检查文件失败 {file_path}: {e}")
        
        # 检查是否有文件被删除
        current_files = set()
        for monitor_dir in MONITOR_DIRS:
            dir_path = self.root_path / monitor_dir
            if dir_path.exists():
                for file_path in dir_path.rglob('*'):
                    if file_path.is_file() and not self.should_ignore(file_path):
                        rel_path = str(file_path.relative_to(self.root_path))
                        current_files.add(rel_path)
        
        deleted_files = set(self.file_states.keys()) - current_files
        for deleted in deleted_files:
            logger.info(f"文件被删除: {deleted}")
            changed.add(deleted)
            del self.file_states[deleted]
        
        return changed
    
    def run_git_command(self, cmd: str) -> tuple:
        """执行git命令"""
        try:
            result = subprocess.run(
                cmd,
                shell=True,
                cwd=self.root_path,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='ignore'
            )
            return result.returncode, result.stdout, result.stderr
        except Exception as e:
            logger.error(f"执行命令失败 {cmd}: {e}")
            return -1, "", str(e)
    
    def auto_commit(self, changed_files: Set[str]):
        """自动提交更改"""
        if not changed_files:
            return
        
        # 显示变更文件
        file_list = "\n  - ".join(sorted(changed_files))
        logger.info(f"检测到 {len(changed_files)} 个文件变更:\n  - {file_list}")
        
        # 1. 如果有未提交的修改且启用了自动stash
        if AUTO_STASH:
            logger.info("正在stash未提交的修改...")
            returncode, stdout, stderr = self.run_git_command(f"{GIT_PATH} stash push -m 'auto-sync: 自动暂存 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}'")
            if returncode == 0 and stdout:
                logger.info(f"stash成功: {stdout.strip()}")
        
        # 2. 拉取最新代码
        logger.info("正在拉取最新代码...")
        returncode, stdout, stderr = self.run_git_command(f"{GIT_PATH} pull origin {GIT_BRANCH}")
        if returncode == 0:
            logger.info("拉取成功")
        else:
            logger.warning(f"拉取失败: {stderr}")
        
        # 3. 添加文件
        logger.info("正在添加文件...")
        for file in changed_files:
            returncode, stdout, stderr = self.run_git_command(f"{GIT_PATH} add \"{file}\"")
            if returncode != 0:
                logger.warning(f"添加文件失败 {file}: {stderr}")
        
        # 4. 提交
        commit_message = f"auto-sync: 自动提交 {len(changed_files)} 个文件\n\n变更文件:\n" + "\n".join(f"- {f}" for f in sorted(changed_files))
        logger.info("正在提交...")
        returncode, stdout, stderr = self.run_git_command(f'{GIT_PATH} commit -m "{commit_message}"')
        
        if returncode == 0:
            logger.info(f"提交成功: {stdout.strip()}")
        else:
            # 可能没有实际变更
            if "nothing to commit" in stderr.lower():
                logger.info("没有需要提交的内容")
                return
            else:
                logger.warning(f"提交失败: {stderr}")
                return
        
        # 5. 推送
        logger.info("正在推送到远程仓库...")
        returncode, stdout, stderr = self.run_git_command(f"{GIT_PATH} push origin {GIT_BRANCH}")
        if returncode == 0:
            logger.info("推送成功!")
            self.changed_files.clear()
        else:
            logger.error(f"推送失败: {stderr}")
        
        # 6. 如果之前stash了，现在pop出来
        if AUTO_STASH:
            logger.info("正在恢复stash的修改...")
            returncode, stdout, stderr = self.run_git_command(f"{GIT_PATH} stash pop")
            if returncode == 0:
                logger.info("恢复成功")
            else:
                logger.warning(f"恢复失败: {stderr}")
        
        self.last_commit_time = time.time()
    
    def run(self):
        """主循环"""
        logger.info("自动同步服务已启动，按 Ctrl+C 停止")
        logger.info(f"轮询间隔: {POLL_INTERVAL}秒")
        
        try:
            while True:
                changed = self.check_changes()
                if changed:
                    self.changed_files.update(changed)
                    # 等待一小段时间，避免连续保存导致的频繁提交
                    time.sleep(2)
                    # 再次检查，确认变更仍然存在
                    confirmed_changes = self.check_changes()
                    if confirmed_changes:
                        logger.info(f"检测到有效变更，开始自动提交...")
                        self.auto_commit(confirmed_changes)
                
                time.sleep(POLL_INTERVAL)
                
        except KeyboardInterrupt:
            logger.info("收到停止信号，正在退出...")
            if self.changed_files:
                logger.info(f"还有 {len(self.changed_files)} 个未提交的变更:")
                for f in sorted(self.changed_files):
                    logger.info(f"  - {f}")
        except Exception as e:
            logger.error(f"监控出错: {e}", exc_info=True)
        finally:
            logger.info("自动同步服务已停止")

def check_git_installed():
    """检查git是否安装"""
    try:
        result = subprocess.run(f"{GIT_PATH} --version", shell=True, capture_output=True, text=True)
        if result.returncode == 0:
            logger.info(f"Git已安装: {result.stdout.strip()}")
            return True
        else:
            logger.error("Git未安装或不在PATH中")
            return False
    except Exception as e:
        logger.error(f"检查Git失败: {e}")
        return False

def main():
    """主函数"""
    print("=" * 60)
    print("Ren'Py 项目自动同步工具")
    print("=" * 60)
    print(f"项目目录: {PROJECT_ROOT}")
    print(f"监控目录: {MONITOR_DIRS}")
    print(f"轮询间隔: {POLL_INTERVAL}秒")
    print("=" * 60)
    print("监控日志将同时输出到屏幕和 auto_sync.log 文件")
    print("按 Ctrl+C 停止监控")
    print("=" * 60)
    
    if not check_git_installed():
        print("错误: Git未安装或配置不正确")
        print("请先安装Git: https://git-scm.com/")
        input("按Enter键退出...")
        return
    
    monitor = FileMonitor(PROJECT_ROOT)
    monitor.run()

if __name__ == "__main__":
    main()