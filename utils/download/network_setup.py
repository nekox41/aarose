"""Explicit, route-specific opt-in for large base-data updates after a speed test."""
import hashlib
import json
from config import get_config_option,set_config_option

def proxy_profile():
    values=[get_config_option('Downloads',key,default) or default for key,default in [('proxy_mode','accelerated'),('proxy_url','')]]
    return hashlib.sha256(json.dumps(values).encode('utf-8')).hexdigest()

def mark_connection_tested(profile):
    if profile!=proxy_profile():return False
    set_config_option('Downloads','tested_proxy',profile)
    return network_ready()

def network_ready():
    return get_config_option('Downloads','tested_proxy','')==proxy_profile()

def update_base_data(callback=None):
    if not network_ready():raise ValueError('请先保存代理设置并成功测速，再更新基础数据。')
    from utils.download.hash_updater import update_hash_files
    return update_hash_files(status_callback=callback)
