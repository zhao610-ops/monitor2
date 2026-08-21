"""
MiroFish Backend - Flask应用工厂
"""

import os
import threading
import warnings

# 抑制 multiprocessing resource_tracker 的警告（来自第三方库如 transformers）
# 需要在所有其他导入之前设置
warnings.filterwarnings("ignore", message=".*resource_tracker.*")

from flask import Flask, request
from flask_cors import CORS

from .config import Config
from .utils.logger import setup_logger, get_logger


def create_app(config_class=Config):
    """Flask应用工厂函数"""
    app = Flask(__name__)
    app.config.from_object(config_class)
    
    # 设置JSON编码：确保中文直接显示（而不是 \uXXXX 格式）
    # Flask >= 2.3 使用 app.json.ensure_ascii，旧版本使用 JSON_AS_ASCII 配置
    if hasattr(app, 'json') and hasattr(app.json, 'ensure_ascii'):
        app.json.ensure_ascii = False
    
    # 设置日志
    logger = setup_logger('mirofish')
    
    # 只在 reloader 子进程中打印启动信息（避免 debug 模式下打印两次）
    is_reloader_process = os.environ.get('WERKZEUG_RUN_MAIN') == 'true'
    debug_mode = app.config.get('DEBUG', False)
    should_log_startup = not debug_mode or is_reloader_process
    
    if should_log_startup:
        logger.info("=" * 50)
        logger.info("MiroFish Backend 启动中...")
        logger.info("=" * 50)
    
    # 启用CORS
    CORS(app, resources={r"/api/*": {"origins": "*"}})
    
    # 注册模拟进程清理函数（确保服务器关闭时终止所有模拟进程）
    from .services.simulation_runner import SimulationRunner
    SimulationRunner.register_cleanup()
    if should_log_startup:
        logger.info("已注册模拟进程清理函数")
    
    # 请求日志中间件
    local_cleanup_completed = False
    local_cleanup_lock = threading.Lock()

    @app.before_request
    def log_request():
        nonlocal local_cleanup_completed
        logger = get_logger('mirofish.request')

        # 测试环境不触碰工作区数据；生产运行时只在首次请求清理一次。
        if not app.config.get('TESTING') and not local_cleanup_completed:
            with local_cleanup_lock:
                if not local_cleanup_completed:
                    try:
                        from .models.project import ProjectManager
                        from .services.simulation_manager import SimulationManager

                        retention_hours = app.config.get(
                            'LOCAL_HISTORY_RETENTION_HOURS',
                            24,
                        )
                        manager = SimulationManager()
                        simulations = manager.list_simulations()
                        referenced_project_ids = {
                            simulation.project_id
                            for simulation in simulations
                            if simulation.project_id
                        }
                        deleted_projects = ProjectManager.cleanup_orphaned_drafts(
                            referenced_project_ids,
                            retention_hours,
                        )
                        deleted_simulations = manager.cleanup_empty_simulation_dirs(
                            retention_hours,
                        )
                        if deleted_projects or deleted_simulations:
                            logger.info(
                                "已清理本地孤立数据: projects=%s simulations=%s",
                                deleted_projects,
                                deleted_simulations,
                            )
                    except Exception:
                        logger.exception("清理本地孤立数据失败")
                    finally:
                        local_cleanup_completed = True

        logger.debug(f"请求: {request.method} {request.path}")
        if request.content_type and 'json' in request.content_type:
            logger.debug(f"请求体: {request.get_json(silent=True)}")
    
    @app.after_request
    def log_response(response):
        logger = get_logger('mirofish.request')
        logger.debug(f"响应: {response.status_code}")
        return response
    
    # 注册蓝图
    from .api import graph_bp, simulation_bp, report_bp
    app.register_blueprint(graph_bp, url_prefix='/api/graph')
    app.register_blueprint(simulation_bp, url_prefix='/api/simulation')
    app.register_blueprint(report_bp, url_prefix='/api/report')
    
    # 健康检查
    @app.route('/health')
    def health():
        return {'status': 'ok', 'service': 'MiroFish Backend'}
    
    if should_log_startup:
        logger.info("MiroFish Backend 启动完成")
    
    return app
