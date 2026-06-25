#!/usr/bin/env python3
"""黄历App 服务器 - 本地生成黄历数据 + 八字排盘 + 智能分析 + 设备绑定 + 记忆模块"""
import http.server
import json
import os
import sys
import io
import urllib.parse
import math
import time
import socketserver
from datetime import datetime
from lunar_python import Lunar, Solar

# 防止中文编码错误导致崩溃
try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace', line_buffering=True)
except Exception:
    pass

BINDING_FILE = os.path.join(os.path.dirname(__file__), 'bindings.json')
QUESTIONS_FILE = os.path.join(os.path.dirname(__file__), 'questions.json')


def _load_bindings():
    if not os.path.exists(BINDING_FILE):
        return {}
    try:
        with open(BINDING_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def _save_bindings(bindings):
    with open(BINDING_FILE, 'w', encoding='utf-8') as f:
        json.dump(bindings, f, ensure_ascii=False, indent=2)


def _load_questions():
    """加载所有提问记录"""
    if not os.path.exists(QUESTIONS_FILE):
        return {}
    try:
        with open(QUESTIONS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def _save_questions(questions):
    """保存提问记录"""
    with open(QUESTIONS_FILE, 'w', encoding='utf-8') as f:
        json.dump(questions, f, ensure_ascii=False, indent=2)


def _get_device_id(headers, client_addr):
    """从请求中生成设备标识：优先用 X-Forwarded-For + User-Agent，回退到 client_addr"""
    forwarded = headers.get('X-Forwarded-For', '')
    ua = headers.get('User-Agent', 'unknown')
    ip = forwarded.split(',')[0].strip() if forwarded else (client_addr[0] if client_addr else 'unknown')
    # 用 IP + UA 前缀生成唯一标识（不含端口，确保同一设备请求间一致性）
    ua_prefix = ua.split('/')[0][:20] if ua else 'unknown'
    return f"{ip}|{ua_prefix}"


class HuangliHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)

        if path == '/api/huangli':
            self.handle_huangli(params)
        elif path == '/api/bind/status':
            self.handle_bind_status()
        elif path == '/api/bind/unbind':
            self.handle_unbind()
        elif path == '/api/questions':
            self.handle_get_questions()
        elif path == '/api/search-dates':
            self.handle_search_dates(params)
        elif path == '/api/daily-fortune':
            self.handle_daily_fortune()
        elif path == '/api/restart':
            self.handle_restart()
        else:
            super().do_GET()

    def do_POST(self):
        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8') if content_length > 0 else '{}'
        parsed = urllib.parse.urlparse(self.path)

        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = {}

        if parsed.path == '/api/bazi':
            self.handle_bazi(data)
        elif parsed.path == '/api/bazi/analyze':
            self.handle_bazi_analyze(data)
        elif parsed.path == '/api/bind/bazi':
            self.handle_bind_bazi(data)
        elif parsed.path == '/api/bind/unbind':
            self.handle_unbind_post(data)
        elif parsed.path == '/api/questions':
            self.handle_save_question(data)
        elif parsed.path == '/api/ai/chat':
            self.handle_ai_chat(data)
        elif parsed.path == '/api/analyze-intent':
            self.handle_analyze_intent(data)
        elif parsed.path == '/api/restart':
            self.handle_restart()
        else:
            self._respond_error(404, 'Not Found')

    # ================================================================
    #  设备绑定管理
    # ================================================================
    def handle_bind_status(self):
        """查询当前设备是否已绑定出生信息（解绑后算未绑定）"""
        device_id = _get_device_id(self.headers, self.client_address)
        bindings = _load_bindings()
        binding = bindings.get(device_id, {})
        bound = device_id in bindings and not binding.get('unbound', False)
        self._respond_json(json.dumps({
            'code': 200,
            'bound': bound,
            'device_id': device_id,
            'data': binding if bound else None,
        }, ensure_ascii=False))

    def handle_bind_bazi(self, data):
        """绑定出生信息到当前设备（一旦绑定不可修改）"""
        device_id = _get_device_id(self.headers, self.client_address)
        bindings = _load_bindings()

        if device_id in bindings and not bindings[device_id].get('unbound', False):
            self._respond_json(json.dumps({
                'code': 400,
                'msg': f'该设备（{device_id}）已绑定出生信息，不可修改',
                'bound': True,
                'device_id': device_id,
            }, ensure_ascii=False))
            return

        year = data.get('year')
        month = data.get('month')
        day = data.get('day')
        hour = data.get('hour', 12)
        minute = data.get('minute', 0)
        gender = data.get('gender', 0)
        calendar_type = data.get('calendar_type', 'solar')  # solar or lunar
        location = data.get('location', '')

        if not all([year, month, day]):
            self._respond_error(400, '出生信息不完整')
            return

        binding = {
            'year': int(year),
            'month': int(month),
            'day': int(day),
            'hour': int(hour),
            'minute': int(minute),
            'gender': int(gender),
            'calendar_type': calendar_type,
            'location': location,
            'bind_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'bound_device': device_id,
        }
        # 如果之前是解绑状态，覆盖保留的记录（清除unbound标记）
        if device_id in bindings:
            binding['unbind_time'] = bindings[device_id].get('unbind_time', '')
        bindings[device_id] = binding
        _save_bindings(bindings)

        self._respond_json(json.dumps({
            'code': 200,
            'msg': '绑定成功，此设备将永久使用该出生信息',
            'bound': True,
            'device_id': device_id,
        }, ensure_ascii=False))

    def handle_unbind(self):
        """GET 解绑确认页面（或直接解绑）"""
        device_id = _get_device_id(self.headers, self.client_address)
        bindings = _load_bindings()
        if device_id not in bindings:
            self._respond_json(json.dumps({'code': 400, 'msg': '该设备未绑定', 'bound': False}, ensure_ascii=False))
            return
        self._respond_json(json.dumps({
            'code': 200,
            'msg': '确认要解绑吗？解绑后历史提问记录仍会保留，重新绑定后可恢复。',
            'device_id': device_id,
            'bound_info': bindings[device_id],
        }, ensure_ascii=False))

    def handle_unbind_post(self, data):
        """POST 执行解绑"""
        confirm = data.get('confirm', False)
        if not confirm:
            self._respond_error(400, '请确认解绑操作')
            return
        device_id = _get_device_id(self.headers, self.client_address)
        bindings = _load_bindings()
        if device_id not in bindings:
            self._respond_json(json.dumps({'code': 400, 'msg': '该设备未绑定', 'bound': False}, ensure_ascii=False))
            return
        # 保留绑定信息用于后续恢复（标记为已解绑但不删除）
        bindings[device_id]['unbound'] = True
        bindings[device_id]['unbind_time'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        _save_bindings(bindings)
        # 注意：提问记录保留在 questions.json 中，不会删除
        self._respond_json(json.dumps({
            'code': 200,
            'msg': '解绑成功！历史提问记录已保留，重新绑定同一设备时可自动恢复。',
            'bound': False,
            'device_id': device_id,
        }, ensure_ascii=False))

    def handle_get_questions(self):
        """获取当前设备的提问历史"""
        device_id = _get_device_id(self.headers, self.client_address)
        all_questions = _load_questions()
        records = all_questions.get(device_id, [])
        # 按时间倒序排列（最新的在前）
        records_sorted = sorted(records, key=lambda r: r.get('timestamp', ''), reverse=True)
        self._respond_json(json.dumps({
            'code': 200,
            'device_id': device_id,
            'records': records_sorted,
            'total': len(records_sorted),
        }, ensure_ascii=False))

    def handle_save_question(self, data):
        """保存提问记录"""
        device_id = _get_device_id(self.headers, self.client_address)
        question = data.get('question', '').strip()
        answer = data.get('answer', '').strip()
        bazi_info = data.get('bazi_info', {})

        if not question or not answer:
            self._respond_error(400, '提问和回答不能为空')
            return

        all_questions = _load_questions()
        if device_id not in all_questions:
            all_questions[device_id] = []

        record = {
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'question': question,
            'answer': answer[:500],  # 截断过长回答
            'bazi_info': bazi_info,
        }
        all_questions[device_id].append(record)
        _save_questions(all_questions)

        self._respond_json(json.dumps({
            'code': 200,
            'msg': '提问已记录',
            'record': record,
        }, ensure_ascii=False))

    # ================================================================
    #  黄历查询
    # ================================================================
    def handle_huangli(self, params):
        try:
            date_str = params.get('date', [None])[0]
            if date_str:
                parts = date_str.split('-')
                solar = Solar.fromYmd(int(parts[0]), int(parts[1]), int(parts[2]))
                l = solar.getLunar()
            else:
                now = datetime.now()
                l = Lunar.fromDate(now)
                solar = l.getSolar()

            data = {
                'code': 200,
                'ynian': solar.getYear(),
                'yyue': solar.getMonth(),
                'yri': solar.getDay(),
                'xingqi': solar.getWeekInChinese(),
                'nyue': l.getMonthInChinese(),
                'nri': l.getDayInChinese(),
                'shengxiao': l.getYearShengXiao(),
                'ganzhinian': l.getYearInGanZhi(),
                'ganzhiyue': l.getMonthInGanZhi(),
                'ganzhiri': l.getDayInGanZhi(),
                'xingxiu': l.getXiu(),
                'jieqi': l.getJieQi() or '',
                'current_jieqi': l.getCurrentJieQi().getName() if l.getCurrentJieQi() else (lambda p=l.getPrevJieQi(), n=l.getNextJieQi(): f'{p.getName()}→{n.getName()}' if (p and n) else '无')(),
                'next_jieqi_name': l.getNextJieQi().getName() if l.getNextJieQi() else '',
                'next_jieqi_date': l.getNextJieQi().getSolar().toYmd() if l.getNextJieQi() else '',
                'zhixing': l.getZhiXing(),
                'yi': '|'.join(l.getDayYi()),
                'ji': '|'.join(l.getDayJi()),
                'lunar_str': l.toFullString(),
            }
            self._respond_json(json.dumps(data, ensure_ascii=False))
        except Exception as e:
            self._respond_error(500, str(e))

    # ================================================================
    #  八字排盘
    # ================================================================
    def handle_bazi(self, data):
        try:
            year = int(data.get('year', 1990))
            month = int(data.get('month', 1))
            day = int(data.get('day', 1))
            hour = int(data.get('hour', 12))
            minute = int(data.get('minute', 0))
            gender = int(data.get('gender', 0))
            calendar_type = data.get('calendar_type', 'solar')
            location = data.get('location', '')

            # 真太阳时调整
            ts_result = _apply_true_solar_time(year, month, day, hour, minute, location)
            if ts_result.get('adjusted'):
                tstr = ts_result.get('true_solar_time', '')
                if tstr:
                    try:
                        adjusted_dt = datetime.strptime(tstr, '%Y-%m-%d %H:%M:%S')
                        year, month, day, hour, minute = adjusted_dt.year, adjusted_dt.month, adjusted_dt.day, adjusted_dt.hour, adjusted_dt.minute
                    except ValueError:
                        pass

            # 支持农历输入
            if calendar_type == 'lunar':
                lunar_input = Lunar.fromYmdHms(year, month, day, hour, minute, 0)
                solar = lunar_input.getSolar()
                lunar = lunar_input
            else:
                solar = Solar.fromYmdHms(year, month, day, hour, minute, 0)
                lunar = solar.getLunar()

            ec = lunar.getEightChar()

            # ---- 四柱八字 ----
            bazi = {
                'year': ec.getYearGan() + ec.getYearZhi(),
                'month': ec.getMonthGan() + ec.getMonthZhi(),
                'day': ec.getDayGan() + ec.getDayZhi(),
                'hour': ec.getTimeGan() + ec.getTimeZhi(),
                'year_gan': ec.getYearGan(), 'year_zhi': ec.getYearZhi(),
                'month_gan': ec.getMonthGan(), 'month_zhi': ec.getMonthZhi(),
                'day_gan': ec.getDayGan(), 'day_zhi': ec.getDayZhi(),
                'hour_gan': ec.getTimeGan(), 'hour_zhi': ec.getTimeZhi(),
                'year_na_yin': ec.getYearNaYin(), 'month_na_yin': ec.getMonthNaYin(),
                'day_na_yin': ec.getDayNaYin(), 'hour_na_yin': ec.getTimeNaYin(),
                'year_wu_xing': ec.getYearWuXing(), 'month_wu_xing': ec.getMonthWuXing(),
                'day_wu_xing': ec.getDayWuXing(), 'hour_wu_xing': ec.getTimeWuXing(),
            }

            # ---- 藏干 ----
            hide_gan = {
                'year': ec.getYearHideGan(), 'month': ec.getMonthHideGan(),
                'day': ec.getDayHideGan(), 'hour': ec.getTimeHideGan(),
            }

            # ---- 十神 ----
            shi_shen = {
                'day': {'gan': ec.getDayShiShenGan(), 'zhi': ec.getDayShiShenZhi()},
                'year': {'gan': ec.getYearShiShenGan(), 'zhi': ec.getYearShiShenZhi()},
                'month': {'gan': ec.getMonthShiShenGan(), 'zhi': ec.getMonthShiShenZhi()},
                'hour': {'gan': ec.getTimeShiShenGan(), 'zhi': ec.getTimeShiShenZhi()},
            }

            # ---- 十神详情（含藏干十神）- 新增 ----
            # 藏干十神: 对地支中的藏干逐一计算十神
            hide_shi_shen = {}
            for pillar_name in ['year', 'month', 'day', 'hour']:
                try:
                    hide_gans = hide_gan.get(pillar_name, [])
                    # lunar_python 的 getXxxShiShenZhi() 返回藏干对应的十神列表
                    if pillar_name == 'year':
                        ss_zhi = ec.getYearShiShenZhi()
                    elif pillar_name == 'month':
                        ss_zhi = ec.getMonthShiShenZhi()
                    elif pillar_name == 'day':
                        ss_zhi = ec.getDayShiShenZhi()
                    elif pillar_name == 'hour':
                        ss_zhi = ec.getTimeShiShenZhi()
                    # 将藏干和十神配对成字典
                    paired = {}
                    if hide_gans and ss_zhi:
                        for i, gan in enumerate(hide_gans):
                            if i < len(ss_zhi):
                                paired[gan] = ss_zhi[i]
                            else:
                                paired[gan] = '—'
                    hide_shi_shen[pillar_name] = paired
                except Exception:
                    hide_shi_shen[pillar_name] = {}

            # ---- 大运 ----
            yun = ec.getYun(gender)
            is_forward = yun.isForward()
            da_yun_list = []
            for dy in yun.getDaYun():
                da_yun_list.append({
                    'start_age': dy.getStartAge(), 'end_age': dy.getEndAge(),
                    'gan_zhi': dy.getGanZhi(),
                    'start_year': dy.getStartYear(), 'end_year': dy.getEndYear(),
                })

            yun_info = {
                'gender': '男' if gender == 0 else '女',
                'is_forward': '顺排' if is_forward else '逆排',
                'start_age': yun.getStartYear(),
                'start_year': yun.getStartSolar().getYear(),
                'start_month': yun.getStartSolar().getMonth(),
                'start_day': yun.getStartSolar().getDay(),
                'da_yun': da_yun_list,
            }

            # ---- 当前大运 + 流年 ----
            now = self._get_bind_now()
            current_age = now.year - year
            current_da_yun = None
            for dy in da_yun_list:
                if dy['start_age'] <= current_age <= dy['end_age']:
                    current_da_yun = dy
                    break

            current_lunar = Lunar.fromDate(now)
            current_year_ganzhi = current_lunar.getYearInGanZhi()
            current_month_ganzhi = current_lunar.getMonthInGanZhi()

            current_ln = None
            for dy_obj in yun.getDaYun():
                if dy_obj.getStartAge() <= current_age <= dy_obj.getEndAge():
                    try:
                        ln_list = dy_obj.getLiuNian(now.year)
                        for ln in ln_list:
                            if ln.getYear() == now.year:
                                current_ln = {'gan_zhi': ln.getGanZhi(), 'year': ln.getYear()}
                                break
                    except Exception:
                        pass
                    break

            score = self._calculate_bazi_score(ec, yun, gender, now.year, year)
            fortune_detail = self._get_fortune_detail(ec, yun, gender, now.year, now.month, year)

            result = {
                'code': 200,
                'solar': f'{solar.getYear()}年{solar.getMonth()}月{solar.getDay()}日 {hour}:{minute:02d}',
                'lunar': lunar.toFullString(),
                'shengxiao': lunar.getYearShengXiao(),
                'bazi': bazi,
                'hide_gan': hide_gan, 'shi_shen': shi_shen,
                'hide_shi_shen': hide_shi_shen,
                'yun': yun_info,
                'current_da_yun': current_da_yun,
                'current_year_ganzhi': current_year_ganzhi,
                'current_month_ganzhi': current_month_ganzhi,
                'current_liu_nian': current_ln or {'gan_zhi': current_year_ganzhi, 'year': now.year},
                'score': score,
                'fortune_detail': fortune_detail,
                'xun_kong': {
                    'year': ec.getYearXunKong(),
                    'month': ec.getMonthXunKong(),
                    'day': ec.getDayXunKong(),
                    'hour': ec.getTimeXunKong()
                },
                'di_shi': {
                    'year': ec.getYearDiShi(),
                    'month': ec.getMonthDiShi(),
                    'day': ec.getDayDiShi(),
                    'hour': ec.getTimeDiShi()
                },
                'zi_zuo': {
                    'year': _get_di_shi(ec.getYearGan(), ec.getYearZhi()),
                    'month': _get_di_shi(ec.getMonthGan(), ec.getMonthZhi()),
                    'day': _get_di_shi(ec.getDayGan(), ec.getDayZhi()),
                    'hour': _get_di_shi(ec.getTimeGan(), ec.getTimeZhi())
                },
                'shen_sha': _get_shen_sha(
                    ec.getYearGan(), ec.getYearZhi(),
                    ec.getMonthGan(), ec.getMonthZhi(),
                    ec.getDayGan(), ec.getDayZhi(),
                    ec.getTimeGan(), ec.getTimeZhi()
                ),
                'gan_relations': _get_gan_relations([
                    ec.getYearGan(), ec.getMonthGan(), ec.getDayGan(), ec.getTimeGan()
                ]),
                'zhi_relations': _get_zhi_relations([
                    ec.getYearZhi(), ec.getMonthZhi(), ec.getDayZhi(), ec.getTimeZhi()
                ]),
                'wuxing_wangshuai': _get_wuxing_wangshuai(ec.getMonthZhi()),
                'true_solar_time': ts_result,
            }
            self._respond_json(json.dumps(result, ensure_ascii=False))
        except Exception as e:
            self._respond_error(500, f'排盘出错: {str(e)}')

    def _get_bind_now(self):
        """获取用于排盘的基准时间：
        如果设备已绑定，返回绑定时刻的datetime，确保排盘结果恒定不变；
        如果未绑定，返回当前datetime。
        """
        device_id = _get_device_id(self.headers, self.client_address)
        bindings = _load_bindings()
        binding = bindings.get(device_id, {})
        # 如果已绑定且未被解绑
        if device_id in bindings and not binding.get('unbound', False):
            bind_time_str = binding.get('bind_time', '')
            if bind_time_str:
                try:
                    return datetime.strptime(bind_time_str, '%Y-%m-%d %H:%M:%S')
                except ValueError:
                    pass
        return datetime.now()

    # ================================================================
    #  智能八字分析 Agent
    # ================================================================
    def handle_bazi_analyze(self, data):
        """AI 智能分析：基于八字出生信息生成客观评测，支持用户提问"""
        try:
            year = int(data.get('year', 1990))
            month = int(data.get('month', 1))
            day = int(data.get('day', 1))
            hour = int(data.get('hour', 12))
            minute = int(data.get('minute', 0))
            gender = int(data.get('gender', 0))
            question = data.get('question', '').strip()
            calendar_type = data.get('calendar_type', 'solar')

            if calendar_type == 'lunar':
                lunar_input = Lunar.fromYmdHms(year, month, day, hour, minute, 0)
                solar = lunar_input.getSolar()
                lunar = lunar_input
            else:
                solar = Solar.fromYmdHms(year, month, day, hour, minute, 0)
                lunar = solar.getLunar()
            ec = lunar.getEightChar()

            # ---- 1. 日主分析 ----
            day_gan = ec.getDayGan()
            day_zhi = ec.getDayZhi()
            day_element_map = {'甲': '木', '乙': '木', '丙': '火', '丁': '火',
                               '戊': '土', '己': '土', '庚': '金', '辛': '金', '壬': '水', '癸': '水'}
            day_element = day_element_map.get(day_gan, '土')
            gan_element_map = {'甲': '阳木', '乙': '阴木', '丙': '阳火', '丁': '阴火',
                               '戊': '阳土', '己': '阴土', '庚': '阳金', '辛': '阴金',
                               '壬': '阳水', '癸': '阴水'}
            day_element_full = gan_element_map.get(day_gan, '土')

            # ---- 2. 五行统计 ----
            all_gan = [ec.getYearGan(), ec.getMonthGan(), ec.getDayGan(), ec.getTimeGan()]
            all_zhi = [ec.getYearZhi(), ec.getMonthZhi(), ec.getDayZhi(), ec.getTimeZhi()]
            zhi_element_map = {
                '子': '水', '丑': '土', '寅': '木', '卯': '木',
                '辰': '土', '巳': '火', '午': '火', '未': '土',
                '申': '金', '酉': '金', '戌': '土', '亥': '水'
            }

            element_count = {'金': 0, '木': 0, '水': 0, '火': 0, '土': 0}
            for g in all_gan:
                e = day_element_map.get(g, '')
                if e:
                    element_count[e] += 1.5
            for z in all_zhi:
                e = zhi_element_map.get(z, '')
                if e:
                    element_count[e] += 0.8

            day_master_strength = element_count.get(day_element, 0)
            max_element = max(element_count, key=element_count.get)
            min_element = min(element_count, key=element_count.get)

            # ---- 3. 身强/身弱 ----
            is_strong = day_master_strength >= 3.5
            producing_map = {'木': '火', '火': '土', '土': '金', '金': '水', '水': '木'}
            consuming_map = {'木': '土', '土': '水', '水': '火', '火': '金', '金': '木'}
            producing_element = producing_map.get(day_element, '')
            consuming_element = consuming_map.get(day_element, '')

            if is_strong:
                favorable_elements = [consuming_element, producing_element]
                unfavorable_elements = [day_element, producing_map.get(producing_element, '')]
                strength_label = "身强"
            else:
                favorable_elements = [day_element, producing_map.get(day_element, '')]
                unfavorable_elements = [consuming_element, producing_map.get(consuming_element, '')]
                strength_label = "身弱"

            favorable_elements = [e for e in favorable_elements if e and e != '']
            unfavorable_elements = [e for e in unfavorable_elements if e and e != '']

            # ---- 4. 十神分析 ----
            shi_shen_list = [
                ec.getYearShiShenGan(), ec.getMonthShiShenGan(),
                ec.getDayShiShenGan(), ec.getTimeShiShenGan()
            ]
            lucky_gods = ['正印', '偏印', '正官', '食神', '正财', '偏财']
            fierce_gods = ['七杀', '伤官', '劫财', '比肩']
            lucky_count = sum(1 for s in shi_shen_list if s in lucky_gods)
            fierce_count = sum(1 for s in shi_shen_list if s in fierce_gods)

            # ---- 5. 大运 ----
            yun = ec.getYun(gender)
            now = self._get_bind_now()
            current_age = now.year - year
            current_dy = None
            for dy in yun.getDaYun():
                if dy.getStartAge() <= current_age <= dy.getEndAge():
                    current_dy = dy
                    break

            # ---- 6. 评分 ----
            score = self._calculate_bazi_score(ec, yun, gender, now.year, year)

            # ---- 7. 综合评述 ----
            unique_elements = sum(1 for v in element_count.values() if v > 0)
            strengths = []
            weaknesses = []

            if unique_elements >= 4:
                strengths.append("五行分布均衡，能量协调，人生各方面发展较为全面。")
            elif unique_elements <= 2:
                weaknesses.append("五行偏枯，某一行过于强旺，需后天补益调和。")
            else:
                strengths.append(f"日主为「{day_element_full}」，{strength_label}，有一定的自我坚持力。")

            if lucky_count >= fierce_count + 1:
                strengths.append("十神配置以吉神为主（正印、正官、食神、正财等），生平多贵人相助，顺遂较多。")
            elif fierce_count >= lucky_count + 1:
                weaknesses.append("十神配置中七杀、伤官、劫财等偏神较多，需注意人际关系和情绪管理。")
            else:
                strengths.append("十神配置吉凶参半，需结合大运流年把握机遇，化解挑战。")

            if element_count.get(max_element, 0) > element_count.get(min_element, 0) * 3:
                weaknesses.append(f"\u300c{max_element}\u300d过旺而\u300c{min_element}\u300d过弱，五行失衡，注意对应脏腑健康。")
            else:
                strengths.append("五行旺衰较为适中，无明显偏颇，身体健康基础良好。")

            if current_dy:
                strengths.append(f"当前正行「{current_dy.getGanZhi()}」大运，此运对事业生活有一定助益。")

            if favorable_elements:
                fav_str = '、'.join(favorable_elements)
                strengths.append(f"命理喜用神为「{fav_str}」，宜多与相关五行方位和发展方向靠拢。")

            # 流年提示
            current_lunar_year = Lunar.fromDate(now)
            ln_ganzhi = current_lunar_year.getYearInGanZhi()
            weaknesses.append(f"{now.year}年流年为「{ln_ganzhi}」，需审时度势，不宜冒进。")

            # ---- 获取今日天干地支（流日） ----
            today_solar = Solar.fromDate(now)
            today_lunar = today_solar.getLunar()
            today_ec = today_lunar.getEightChar()
            today_day_gan = today_ec.getDayGan()
            today_day_zhi = today_ec.getDayZhi()
            today_month_gan = today_ec.getMonthGan()
            today_month_zhi = today_ec.getMonthZhi()
            today_year_gan = today_ec.getYearGan()
            today_year_zhi = today_ec.getYearZhi()

            # ---- 8. 回复用户提问 ----
            if question:
                answer = self._answer_question(question, {
                    'day_gan': day_gan, 'day_zhi': day_zhi, 'day_element': day_element,
                    'day_element_full': day_element_full,
                    'strength_label': strength_label, 'score': score,
                    'favorable': favorable_elements, 'unfavorable': unfavorable_elements,
                    'current_da_yun': current_dy.getGanZhi() if current_dy else '—',
                    'element_count': element_count,
                    'shi_shen_list': shi_shen_list,
                    'lucky_count': lucky_count,
                    'fierce_count': fierce_count,
                    'all_gan': all_gan,
                    'all_zhi': all_zhi,
                    'ec': ec,
                    'yun': yun,
                    'gender': gender,
                    # 今日流日数据
                    'today_year_gan': today_year_gan, 'today_year_zhi': today_year_zhi,
                    'today_month_gan': today_month_gan, 'today_month_zhi': today_month_zhi,
                    'today_day_gan': today_day_gan, 'today_day_zhi': today_day_zhi,
                })
            else:
                answer = "请告诉我您想了解的具体方面（如事业、财运、感情、健康等），我将为您做详细分析。"

            result = {
                'code': 200,
                'day_master': day_gan,
                'day_element': day_element_full,
                'strength': strength_label,
                'element_count': {k: round(v, 1) for k, v in element_count.items()},
                'favorable_elements': favorable_elements,
                'unfavorable_elements': unfavorable_elements,
                'lucky_gods_count': lucky_count,
                'fierce_gods_count': fierce_count,
                'score': score,
                'strengths': strengths[:3],
                'weaknesses': weaknesses[:3],
                'answer': answer,
            }
            self._respond_json(json.dumps(result, ensure_ascii=False))
        except Exception as e:
            self._respond_error(500, f'分析出错: {str(e)}')

    def _answer_question(self, question, ctx):
        """深度八字分析引擎：基于出生八字+今日流日，给出精准个性化回答"""
        q = question.strip()
        day_gan = ctx['day_gan']
        day_zhi = ctx.get('day_zhi', '')
        day_element = ctx.get('day_element_full', ctx.get('day_element', ''))
        fav = ctx['favorable']
        unfav = ctx['unfavorable']
        da_yun = ctx['current_da_yun']
        score = ctx['score']
        ss_list = ctx.get('shi_shen_list', [])
        is_strong = ctx['strength_label'] == '身强'
        all_gan = ctx.get('all_gan', [])
        all_zhi = ctx.get('all_zhi', [])
        gender = ctx.get('gender', 0)

        # ====== 流日冲合刑害分析 ======
        today_dg = ctx.get('today_day_gan', '')
        today_dz = ctx.get('today_day_zhi', '')
        today_mg = ctx.get('today_month_gan', '')
        today_mz = ctx.get('today_month_zhi', '')

        # 天干冲克
        gan_chong = {'甲': '庚', '乙': '辛', '丙': '壬', '丁': '癸', '戊': '甲', '己': '乙', '庚': '丙', '辛': '丁', '壬': '戊', '癸': '己'}
        # 天干五合
        gan_he = {'甲': '己', '乙': '庚', '丙': '辛', '丁': '壬', '戊': '癸', '己': '甲', '庚': '乙', '辛': '丙', '壬': '丁', '癸': '戊'}
        # 地支六冲
        zhi_liu_chong = {'子': '午', '丑': '未', '寅': '申', '卯': '酉', '辰': '戌', '巳': '亥', '午': '子', '未': '丑', '申': '寅', '酉': '卯', '戌': '辰', '亥': '巳'}
        # 地支六合
        zhi_liu_he = {'子': '丑', '丑': '子', '寅': '亥', '亥': '寅', '卯': '戌', '戌': '卯', '辰': '酉', '酉': '辰', '巳': '申', '申': '巳', '午': '未', '未': '午'}

        sheng_map = {'金': '水', '水': '木', '木': '火', '火': '土', '土': '金'}
        ke_map = {'金': '木', '木': '土', '土': '水', '水': '火', '火': '金'}
        gan_element = {'甲': '木', '乙': '木', '丙': '火', '丁': '火', '戊': '土', '己': '土', '庚': '金', '辛': '金', '壬': '水', '癸': '水'}
        zhi_element = {'子': '水', '丑': '土', '寅': '木', '卯': '木', '辰': '土', '巳': '火', '午': '火', '未': '土', '申': '金', '酉': '金', '戌': '土', '亥': '水'}
        day_element_base = gan_element.get(day_gan, '')

        # 分析流日与命局的交互
        today_conflicts = []
        today_harmonies = []
        pillar_names = ['年柱', '月柱', '日柱', '时柱']
        for idx in range(min(4, len(all_gan))):
            g, z = all_gan[idx], all_zhi[idx]
            pn = pillar_names[idx]
            # 冲
            if today_dg and gan_chong.get(g) == today_dg:
                today_conflicts.append(f"{pn}天干被流日冲克")
            if today_dz and zhi_liu_chong.get(z) == today_dz:
                today_conflicts.append(f"{pn}地支被流日冲破")
            # 合
            if today_dg and gan_he.get(g) == today_dg:
                today_harmonies.append(f"{pn}天干与流日相合")
            if today_dz and zhi_liu_he.get(z) == today_dz:
                today_harmonies.append(f"{pn}地支与流日六合")

        day_favor = 0  # 流日对日主的生助分
        day_penalty = 0  # 流日对日主的克害分
        if today_dg:
            td_el = gan_element.get(today_dg, '')
            if sheng_map.get(td_el) == day_element_base:
                day_favor += 2
            if ke_map.get(td_el) == day_element_base:
                day_penalty += 1
        if today_dz:
            tz_el = zhi_element.get(today_dz, '')
            if sheng_map.get(tz_el) == day_element_base:
                day_favor += 1
            if ke_map.get(tz_el) == day_element_base:
                day_penalty += 1
        if zhi_liu_chong.get(today_dz) == day_zhi:
            day_penalty += 2
            today_conflicts.append("⚠️ 流日冲日柱，今日气场极不稳定")

        # ====== 主题检测 ======
        def has_topic(keywords):
            return any(kw in q for kw in keywords)

        topics = []
        answers = []

        # ---- 考试/学业 ----
        if has_topic(['六级', '考试', '考研', '高考', '中考', '期末', '测验', '笔试', '面试', '通过', '及格', '能不能过', '能过吗']):
            topics.append('exam')
            yin_gods = ['正印', '偏印']
            has_yin = any(s in yin_gods for s in ss_list)
            # 印星所在柱
            yin_pillars = [pillar_names[i] for i, s in enumerate(ss_list[:4]) if s in yin_gods]
            # 计算考试得分
            exam_score = 50
            if has_yin:
                exam_score += 15
            if is_strong:
                exam_score += 5
            else:
                exam_score -= 5
            exam_score += day_favor * 5
            exam_score -= day_penalty * 7
            exam_score = max(10, min(98, exam_score))

            answers.append("【考试运势分析】")
            if has_yin:
                ans = f"✅ 命带{'/'.join(yin_gods)}"
                if yin_pillars:
                    ans += f"，落于{'、'.join(yin_pillars)}"
                ans += "，学业根基不错。"
                answers.append(ans)
            else:
                answers.append("❌ 命局印星不显，学习上需付出更多努力。")

            # 流日影响
            if day_penalty >= 2:
                answers.append(f"⚠️ 今日流日「{today_dg}{today_dz}」与您命局强烈冲克，思维混乱、注意力难集中，今日考试大凶，极易发挥失常！")
            elif day_penalty >= 1:
                answers.append(f"⚠️ 今日流日对您有克制，考试会遇到一些难题或干扰。")
            elif day_favor >= 2:
                answers.append(f"🌟 今日流日生助命局，头脑清晰、文思泉涌，非常适合考试！")
            else:
                answers.append(f"今日流日关系平常，考试发挥取决于准备程度。")

            if exam_score >= 70:
                answers.append(f"📊 综合判定：**可以过**（得分{exam_score}分）。")
            elif exam_score >= 50:
                answers.append(f"📊 综合判定：**有希望但有风险**（得分{exam_score}分）。")
            else:
                answers.append(f"📊 综合判定：**恐怕很难通过**（得分{exam_score}分），今日气场不利。")

        # ---- 财运 (深度个性化) ----
        if has_topic(['财运', '财', '赚钱', '发财', '收入', '求财', '偏财', '正财']):
            topics.append('wealth')
            zheng_cai_pos = [i for i, s in enumerate(ss_list[:4]) if s == '正财']
            pian_cai_pos = [i for i, s in enumerate(ss_list[:4]) if s == '偏财']
            detail_map = {0: '年柱（祖上/早年财运）', 1: '月柱（青年/父母财运）', 2: '日柱（中年自身财运）', 3: '时柱（晚年/子女财运）'}
            # 财星五行
            cai_element = {'木': '土', '火': '金', '土': '水', '金': '木', '水': '火'}.get(day_element_base)
            cai_day_score = 0
            if cai_element:
                for e in [zhi_element.get(today_dz, ''), gan_element.get(today_dg, '')]:
                    if sheng_map.get(e) == cai_element: cai_day_score += 1
                    if ke_map.get(e) == cai_element: cai_day_score -= 1

            answers.append("【财运深度分析】")
            if zheng_cai_pos or pian_cai_pos:
                for i in zheng_cai_pos:
                    answers.append(f"正财在{detail_map.get(i, f'{i}柱')}，财运稳定，适合主业勤劳致富。")
                for i in pian_cai_pos:
                    answers.append(f"偏财在{detail_map.get(i, f'{i}柱')}，有机遇得意外之财，但投机风险极大。")
            else:
                has_cai_hide = False
                answers.append("命局财星不显，求财较为辛苦。" + ("身强还能担财。" if is_strong else "身弱财来财去难积蓄。"))

            if '劫财' in ss_list:
                answers.append("⚠️ 劫财透干，一生忌与人合伙或借钱，否则财去人不回。")
            if is_strong and (zheng_cai_pos or pian_cai_pos):
                answers.append("身强能担财，财运格局不错。")
            elif not is_strong and (zheng_cai_pos or pian_cai_pos):
                answers.append("⚠️ 身弱财旺反为忌，钱多压力大，甚至因财惹祸。")

            if cai_day_score >= 1:
                answers.append("🌟 今日流日生财，适合谈合作、收账、投资。")
            elif cai_day_score <= -1:
                answers.append("⚠️ 今日流日克财，不宜大额交易或投资，容易亏损。")
            else:
                answers.append("今日财运平平，不宜有大动作。")

        # ---- 事业 ----
        if has_topic(['事业', '工作', '职业', '仕途', '求职', '跳槽', '应聘', '职场', '升职', '晋升']):
            topics.append('career')
            guan_pos = [(i, ss_list[i]) for i in range(min(4, len(ss_list))) if ss_list[i] in ('正官', '七杀')]
            yin_star = [ss_list[i] for i in range(min(4, len(ss_list))) if ss_list[i] in ('正印', '偏印')]
            detail_guan = {0: '年柱（祖上荫庇）', 1: '月柱（青年事业）', 2: '日柱（中年成就）', 3: '时柱（晚年地位）'}

            answers.append("【事业深度分析】")
            if guan_pos:
                for idx, st in guan_pos:
                    d = detail_guan.get(idx, f'{idx}柱')
                    if st == '正官':
                        answers.append(f"正官在{d}，做事循规蹈矩，有领导才能。")
                    else:
                        answers.append(f"⚠️ 七杀在{d}，事业路竞争残酷，易遭人排挤暗算。")
            else:
                answers.append("官星不显，不适合走仕途或做管理，宜专注技术或自由职业。")
            if yin_star:
                answers.append("印星护身，有贵人相助。")
            else:
                answers.append("印星不显，凡事靠自己。")
            if has_topic(['跳槽', '求职', '应聘']):
                if day_favor > day_penalty:
                    answers.append("🌟 今日流日相合，适合面试或投简历。")
                else:
                    answers.append("⚠️ 今日流日有冲克，面试易出岔子，建议另择吉日。")

        # ---- 感情 ----
        if has_topic(['感情', '婚姻', '爱情', '姻缘', '恋爱', '配偶', '结婚', '伴侣', '缘分', '桃花']):
            topics.append('love')
            is_male = gender == 0
            love_stars = [(i, ss_list[i]) for i in range(min(4, len(ss_list)))
                          if ss_list[i] in (('正财', '偏财') if is_male else ('正官', '七杀'))]
            detail_love = {0: '年柱（早恋难成）', 1: '月柱（桃花旺但多虚花）', 2: '日柱（婚姻质量关键）', 3: '时柱（晚婚稳定）'}

            answers.append("【感情深度分析】")
            if love_stars:
                for idx, st in love_stars:
                    d = detail_love.get(idx, f'{idx}柱')
                    if is_male:
                        answers.append(f"{st}在{d}，感情有基础。")
                    else:
                        answers.append(f"{st}在{d}，{'七杀在日柱易争吵' if st == '七杀' else '感情尚可'}。")
            else:
                answers.append("姻缘星不显，" + ("难遇真心人" if is_male else "对异性要求高，易错过良缘。"))
            if '伤官' in ss_list:
                answers.append("⚠️ 伤官入命，感情挑剔苛刻，易分手。")
            if '劫财' in ss_list and is_male:
                answers.append("⚠️ 劫财争财争妻，感情易有第三者。")

        # ---- 健康 ----
        if has_topic(['健康', '身体', '疾病', '生病', '治病', '养生', '生死', '寿命', '死亡', '受伤', '手术']):
            topics.append('health')
            health_map = {'金': '肺、大肠', '木': '肝、胆', '水': '肾、膀胱', '火': '心、小肠', '土': '脾、胃'}
            disease_map = {'金': '肺癌、肠癌', '木': '肝癌、胆结石', '水': '尿毒症、膀胱癌', '火': '心脏病、中风', '土': '胃癌、糖尿病'}
            ec = ctx.get('element_count', {})
            answers.append("【健康深度分析】")
            if ec:
                min_el = min(ec, key=ec.get)
                max_el = max(ec, key=ec.get)
                answers.append(f"命局「{min_el}」最弱（{health_map.get(min_el, '相关')}），「{max_el}」最强。")
                answers.append(f"⚠️ {health_map.get(min_el, '相关')}易出问题，中年后可能发展为{disease_map.get(min_el, '严重疾病')}。")
                if ec.get(max_el, 0) > ec.get(min_el, 0) * 3:
                    answers.append(f"🔴 五行严重失衡，{disease_map.get(max_el, '相关')}的流年需警惕，有突发急症甚至死亡风险。")
            if day_penalty >= 1:
                answers.append(f"⚠️ 今日流日克日主，易疲倦乏力，不宜过度劳累。")
            elif day_favor >= 1:
                answers.append(f"🌟 今日流日生日主，精神状态不错，适合锻炼养生。")

        # ---- 今日/出行 ----
        if has_topic(['今天', '今日', '出门', '出行', '宜忌', '黄历']):
            topics.append('today')
            answers.append("【今日运势提醒】")
            answers.append(f"今日干支：{ctx.get('today_year_gan','')}{ctx.get('today_year_zhi','')}年 {today_mg}{today_mz}月 {today_dg}{today_dz}日")
            if today_conflicts:
                answers.append(f"⚠️ 不利因素：{'、'.join(today_conflicts[:3])}")
                if any('冲' in c for c in today_conflicts):
                    answers.append("🔴 流日冲动命局，今日诸事不宜，出门可能有意外！")
            else:
                answers.append("今日流日与命局无冲克，相对平稳。")
            if today_harmonies:
                answers.append(f"✅ 有利因素：{'、'.join(today_harmonies[:2])}")
            if has_topic(['出门', '出行']):
                if day_penalty >= 1:
                    answers.append("🔴 **今日出门不利**，轻则破财丢物，重则发生意外受伤！")
                else:
                    answers.append("今日可以出行，注意交通安全。")

        # ---- 综合/默认 ----
        # 只在没有匹配到任何特定主题时才显示综合运势
        if not topics:
            topics.append('general')
            answers.append("【综合命局分析】")
            if score >= 80:
                answers.append(f"八字综合评分{score}分，命局上佳。")
            elif score >= 60:
                answers.append(f"八字综合评分{score}分，命局中上，人生有起有伏。")
            elif score >= 40:
                answers.append(f"八字综合评分{score}分，命局偏弱，人生多磨难。")
            else:
                answers.append(f"八字综合评分{score}分，命局较弱。")
            answers.append(f"日主「{day_gan}」属「{day_element}」——{'身强能担财官' if is_strong else '身弱不胜财官'}。")
            # 十神细节
            from collections import Counter
            ss_counter = Counter(ss_list[:4])
            details = []
            for s, cnt in ss_counter.most_common():
                if s in ('正官', '七杀') and cnt >= 2: details.append(f"官杀混杂（{s}×{cnt}），事业感情多波折")
                elif s in ('正印', '偏印') and cnt >= 2: details.append(f"印星重重（{s}×{cnt}），聪明但依赖心强")
                elif s == '伤官' and cnt >= 2: details.append(f"伤官过旺（×{cnt}），才华横溢但易得罪人")
                elif s == '劫财': details.append(f"劫财{cnt}粒，一生钱财竞争大")
            if details:
                answers.append("十神细节：")
                answers.extend(['• ' + d for d in details[:3]])
            if fav: answers.append(f"✅ 喜用五行：{'、'.join(fav)}")
            if unfav: answers.append(f"❌ 忌用五行：{'、'.join(unfav)}")
            answers.append(f"当前大运「{da_yun}」")
            if today_conflicts:
                answers.append(f"⚠️ 今日流日冲克：{'、'.join(today_conflicts[:2])}")
            elif today_harmonies:
                answers.append(f"🌟 今日流日相合：{'、'.join(today_harmonies[:2])}")

        # 最终保底
        if not answers:
            answers = ["【综合评测】"]
            answers.append(f"八字综合评分{score}分。")
            if score >= 80: answers.append("命局上佳。")
            elif score >= 60: answers.append("命局中上。")
            elif score >= 45: answers.append("命局中等偏弱。")
            else: answers.append("命局偏弱。")
            answers.append(f"日主「{day_gan}」{'身强' if is_strong else '身弱'}。")
            if fav: answers.append(f"喜用五行：{'、'.join(fav)}")
            if unfav: answers.append(f"忌用五行：{'、'.join(unfav)}")
            if today_conflicts: answers.append(f"⚠️ 今日有冲克：{'、'.join(today_conflicts[:2])}")
            answers.append(f"当前大运「{da_yun}」")

        return '\n'.join(answers)

    # ================================================================
    #  八字评分算法
    # ================================================================
    def _calculate_bazi_score(self, ec, yun, gender, current_year, birth_year):
        """综合评分 (0-100)"""
        elements = [ec.getYearWuXing(), ec.getMonthWuXing(),
                    ec.getDayWuXing(), ec.getTimeWuXing()]
        unique_chars = set()
        for e in elements:
            for char in e:
                unique_chars.add(char)
        wu_xing_count = sum(1 for ch in ['金', '木', '水', '火', '土'] if ch in str(unique_chars))
        balance_score = min(25, wu_xing_count * 5)

        favorable = ['正印', '偏印', '正官', '食神', '正财', '偏财']
        unfavorable = ['七杀', '伤官', '劫财', '比肩']
        fav_count = sum(1 for ss in [
            ec.getYearShiShenGan(), ec.getMonthShiShenGan(),
            ec.getDayShiShenGan(), ec.getTimeShiShenGan()
        ] if ss in favorable)
        unfav_count = sum(1 for ss in [
            ec.getYearShiShenGan(), ec.getMonthShiShenGan(),
            ec.getDayShiShenGan(), ec.getTimeShiShenGan()
        ] if ss in unfavorable)
        net = fav_count - unfav_count
        shishen_score = min(25, max(0, 13 + net * 3))

        current_age = current_year - birth_year
        da_yun_list = yun.getDaYun()
        in_good_da_yun = False
        for dy in da_yun_list:
            if dy.getStartAge() <= current_age <= dy.getEndAge():
                day_gan = ec.getDayGan()
                element_map = {'甲': '木', '乙': '木', '丙': '火', '丁': '火',
                               '戊': '土', '己': '土', '庚': '金', '辛': '金',
                               '壬': '水', '癸': '水'}
                gan_zhi = dy.getGanZhi()
                dy_gan = gan_zhi[0]
                dy_element = None
                for k, v in element_map.items():
                    if dy_gan == k:
                        dy_element = v
                        break
                day_element = element_map.get(day_gan, '土')
                producing = {'木': '火', '火': '土', '土': '金', '金': '水', '水': '木'}
                if dy_element and producing.get(dy_element) == day_element:
                    in_good_da_yun = True
                elif dy_element == day_element:
                    in_good_da_yun = True
                break
        da_yun_score = 22 if in_good_da_yun else 16

        liu_nian_score = 18

        total = balance_score + shishen_score + da_yun_score + liu_nian_score
        return min(100, max(30, total))

    # ================================================================
    #  运势详情
    # ================================================================
    def _get_fortune_detail(self, ec, yun, gender, current_year, current_month, birth_year):
        current_age = current_year - birth_year
        da_yun_list = yun.getDaYun()
        current_dy = None
        for dy in da_yun_list:
            if dy.getStartAge() <= current_age <= dy.getEndAge():
                current_dy = dy
                break

        detail = {
            'today': '今日运势平稳，宜按计划行事，不宜冒进。',
            'this_month': '本月运势整体向好，把握良机。',
            'recent_months': '近几个月运势稳中有升，秋季后渐入佳境。',
            'recent_years': '近幾年运势呈上升趋势，宜积极规划。',
        }

        if current_dy:
            dy_gan_zhi = current_dy.getGanZhi()
            detail['current_da_yun_desc'] = f'当前正行「{dy_gan_zhi}」大运'
            try:
                ln_list = current_dy.getLiuNian(current_year)
                for ln in ln_list:
                    if ln.getYear() == current_year:
                        ln_gan_zhi = ln.getGanZhi()
                        detail['year_liu_nian'] = f'{current_year}年为「{ln_gan_zhi}」流年'
                        detail['today'] = '今日运势中平，宜稳中求进，大事谨慎。'
                        detail['this_month'] = '本月运势平顺，宜守不宜攻，稳扎稳打。'
                        detail['recent_months'] = '近三个月运势稳中有升，注意把握秋冬时机。'
                        detail['recent_years'] = f'{current_year-2}-{current_year+2}年整体运势良好，把握大运「{dy_gan_zhi}」之助，事业生活皆有进展。'
                        break
            except Exception:
                pass

        return detail

    # ================================================================
    #  智能体：意图分析（输入想做之事 → 匹配黄历关键词）
    # ================================================================
    def handle_analyze_intent(self, data):
        """将用户输入的自然语言匹配到黄历宜忌关键词（可对接LLM API）"""
        text = data.get('text', '').strip()
        if not text:
            self._respond_json(json.dumps({'code': 400, 'msg': '请输入想做的事情'}, ensure_ascii=False))
            return

        # LLM API 扩展点：若设置了 LLM_API_KEY 环境变量，可调用大模型
        llm_key = os.environ.get('LLM_API_KEY', '')
        if llm_key:
            # TODO: 接入 LLM API 进行语义理解
            pass

        # 本地关键词匹配
        matched = self._match_keywords(text)
        self._respond_json(json.dumps({
            'code': 200,
            'input': text,
            'matched_yi': matched['yi'],
            'matched_ji': matched['ji'],
            'score': matched['score'],
        }, ensure_ascii=False))

    # ================================================================
    #  日期搜索 API（查询未来 N 天内的黄历，筛选适合某事的日期）
    # ================================================================
    def handle_search_dates(self, params):
        """搜索未来5年内适合某事的日期"""
        from datetime import timedelta

        keywords_str = params.get('keywords', [''])[0]
        days = int(params.get('days', ['1825'])[0])  # 默认5年
        if days > 1825:
            days = 1825

        if not keywords_str:
            self._respond_json(json.dumps({'code': 400, 'msg': '请提供关键词'}, ensure_ascii=False))
            return

        keywords = [k.strip() for k in keywords_str.split(',') if k.strip()]
        max_results = int(params.get('max', ['50'])[0])

        now = datetime.now()
        results = []
        checked = 0

        for i in range(days):
            d = now + timedelta(days=i)
            try:
                solar = Solar.fromYmd(d.year, d.month, d.day)
                lunar = solar.getLunar()
                yi = lunar.getDayYi()
                ji = lunar.getDayJi()

                # 计算匹配度
                yi_match = [k for k in keywords if k in yi]
                ji_match = [k for k in keywords if k in ji]
                score = len(yi_match) * 2 - len(ji_match)  # 宜+2分，忌-1分

                if yi_match or (ji_match and score >= 0):
                    results.append({
                        'date': d.strftime('%Y-%m-%d'),
                        'weekday': solar.getWeekInChinese(),
                        'yi': yi_match,
                        'ji': ji_match,
                        'yi_all': yi,
                        'ji_all': ji,
                        'score': score,
                        'ganzhi': f"{lunar.getYearInGanZhi()}年 {lunar.getMonthInGanZhi()}月 {lunar.getDayInGanZhi()}日",
                        'lunar_date': f"{lunar.getMonthInChinese()}月{lunar.getDayInChinese()}",
                        'shengxiao': lunar.getYearShengXiao(),
                    })
                checked += 1
                if len(results) >= max_results:
                    break
            except Exception:
                continue

        results.sort(key=lambda r: (-r['score'], r['date']))
        self._respond_json(json.dumps({
            'code': 200,
            'total': len(results),
            'checked': checked,
            'results': results,
        }, ensure_ascii=False))

    # ================================================================
    #  今日运势 API（八字 + 今日黄历 → 评分）
    # ================================================================
    def handle_daily_fortune(self):
        """基于绑定八字 + 今日黄历，计算当日运势评分"""
        device_id = _get_device_id(self.headers, self.client_address)
        bindings = _load_bindings()
        binding = bindings.get(device_id, {})

        if not binding or binding.get('unbound', False):
            self._respond_json(json.dumps({'code': 400, 'msg': '未绑定', 'bound': False}, ensure_ascii=False))
            return

        try:
            now = datetime.now()
            today_lunar = Lunar.fromDate(now)
            solar = today_lunar.getSolar()

            # 今日黄历
            yi = today_lunar.getDayYi()
            ji = today_lunar.getDayJi()
            shengxiao = today_lunar.getYearShengXiao()
            ganzhi = f"{today_lunar.getYearInGanZhi()} {today_lunar.getMonthInGanZhi()} {today_lunar.getDayInGanZhi()}"

            # 计算八字基础分（调用已有逻辑）
            gender = binding.get('gender', 0)
            birth_year = binding.get('year', 1990)
            birth_month = binding.get('month', 1)
            birth_day = binding.get('day', 1)
            birth_hour = binding.get('hour', 12)
            birth_minute = binding.get('minute', 0)
            calendar_type = binding.get('calendar_type', 'solar')

            if calendar_type == 'lunar':
                lunar_input = Lunar.fromYmdHms(birth_year, birth_month, birth_day, birth_hour, birth_minute, 0)
            else:
                solar_birth = Solar.fromYmdHms(birth_year, birth_month, birth_day, birth_hour, birth_minute, 0)
                lunar_input = solar_birth.getLunar()

            ec = lunar_input.getEightChar()
            yun = ec.getYun(gender)
            base_score = self._calculate_bazi_score(ec, yun, gender, now.year, birth_year)

            # 今日黄历加减分
            bonus = 0
            user_shengxiao = lunar_input.getYearShengXiao()
            if user_shengxiao == shengxiao:
                bonus += 5  # 本命年加分

            # 宜中若有生扶八字日主的
            day_gan = ec.getDayGan()
            wuxing_map = {'甲乙': '木', '丙丁': '火', '戊己': '土', '庚辛': '金', '壬癸': '水'}
            day_wuxing = ''
            for k, v in wuxing_map.items():
                if day_gan in k:
                    day_wuxing = v
                    break
            sheng_wuxing = {'木': '水', '火': '木', '土': '火', '金': '土', '水': '金'}
            sheng_wuxing_str = sheng_wuxing.get(day_wuxing, '')

            # 简单加分：宜中有生助日主五行的活动
            wuxing_yi_map = {'水': ['沐浴', '开渠'], '木': ['栽种', '牧养'], '火': ['祭祀', '祈福'],
                           '土': ['修造', '动土'], '金': ['交易', '立券']}
            for yi_item in yi:
                for wx, items in wuxing_yi_map.items():
                    if yi_item in items and wx == sheng_wuxing_str:
                        bonus += 3

            total_score = min(100, max(0, base_score + bonus))

            # 评语
            if total_score >= 85:
                comment = '今日运势上佳，诸事顺遂，宜把握机会！'
            elif total_score >= 70:
                comment = '今日运势良好，平稳中见机遇，适合规划行动。'
            elif total_score >= 55:
                comment = '今日运势一般，宜稳扎稳打，不宜冒进。'
            else:
                comment = '今日运势偏低，宜静不宜动，注意保持心态平和。'

            self._respond_json(json.dumps({
                'code': 200,
                'bound': True,
                'date': now.strftime('%Y-%m-%d'),
                'lunar_date': f"{today_lunar.getMonthInChinese()}月{today_lunar.getDayInChinese()}",
                'ganzhi': ganzhi,
                'shengxiao': shengxiao,
                'yi': yi,
                'ji': ji,
                'score': total_score,
                'base_score': base_score,
                'bonus': bonus,
                'comment': comment,
            }, ensure_ascii=False))
        except Exception as e:
            self._respond_error(500, f'运势计算失败: {str(e)}')

    # ================================================================
    #  关键词匹配引擎
    # ================================================================
    _KEYWORD_MAP = {
        # 婚恋
        '结婚': ['嫁娶'], '婚礼': ['嫁娶'], '订婚': ['订婚', '纳采'], '相亲': ['会亲友'],
        '求婚': ['嫁娶', '订婚'], '见家长': ['会亲友'], '领证': ['嫁娶'],
        '成婚': ['嫁娶'], '成亲': ['嫁娶'], '大喜': ['嫁娶'], '摆酒': ['嫁娶'],
        '办喜事': ['嫁娶'], '娶亲': ['嫁娶'], '嫁人': ['嫁娶'], '找对象': ['嫁娶', '会亲友'],
        '处对象': ['嫁娶', '会亲友'], '谈恋爱': ['嫁娶', '会亲友'], '扯证': ['嫁娶'],
        '登记结婚': ['嫁娶'], '婚宴': ['嫁娶'], '办婚礼': ['嫁娶'], '度蜜月': ['嫁娶', '出行'],
        '摆婚宴': ['嫁娶'], '纳征': ['纳采'], '下聘': ['纳采'], '提亲': ['纳采'],
        '说媒': ['纳采'], '约会': ['会亲友'], '上门': ['嫁娶'], '回门': ['嫁娶'],
        # 搬家
        '搬家': ['移徙', '入宅', '搬家'], '入住': ['入宅'], '迁居': ['移徙'],
        '新房': ['入宅', '搬家'], '乔迁': ['移徙', '入宅'],
        '搬迁': ['移徙'], '搬新家': ['移徙', '入宅'], '换房子': ['移徙', '入宅'],
        '租房': ['入宅'], '买房': ['入宅', '交易'], '安家': ['入宅'], '落户': ['入宅'],
        '搬场': ['移徙'], '挪窝': ['移徙'], '换住处': ['移徙'], '置办家业': ['入宅'],
        '购置房产': ['入宅', '交易'], '安家置业': ['入宅'],
        '布置房间': ['安床'], '换锁': ['安门'], '装窗帘': ['安床'], '买家电': ['安床'],
        # 事业
        '开业': ['开市', '开业', '交易'], '开店': ['开市', '开业'], '开张': ['开市'],
        '上班': ['上官', '见工'], '入职': ['见工', '上官'], '面试': ['见工'],
        '签合同': ['立券', '交易'], '做生意': ['交易', '开市', '立券'],
        '投资': ['交易', '立券'], '谈合作': ['交易', '会亲友'],
        '辞职': ['解除'], '跳槽': ['见工'],
        '开铺': ['开市', '开业'], '开公司': ['开市', '开业'], '创业': ['开市', '开业'],
        '营业': ['开市'], '挂牌': ['开市'], '揭牌': ['开市'], '搞活动': ['开市', '会亲友'],
        '促销': ['开市'], '店庆': ['开市', '会亲友'], '开张大吉': ['开市', '开业'],
        '剪彩': ['开市'], '启动仪式': ['开市'], '项目启动': ['开市'],
        '业务拓展': ['交易'], '谈项目': ['交易', '会亲友'], '跑业务': ['交易', '出行'],
        '见客户': ['会亲友'], '商务谈判': ['交易', '会亲友'], '签协议': ['立券'],
        '订合同': ['立券'], '立约': ['立券'], '注册公司': ['开市'], '办执照': ['开市'],
        # 学业
        '上学': ['入学'], '开学': ['入学'], '考试': ['祈福', '祭祀'],
        '学习': ['入学'], '拜师': ['入学'],
        '报名': ['入学'], '考研': ['祈福', '入学'], '考公': ['祈福', '入学'],
        '考证': ['祈福', '入学'], '读书': ['入学'], '上课': ['入学'], '学艺': ['入学'],
        '留学': ['入学', '出行'], '写作业': ['入学'], '做课题': ['入学'],
        '答辩': ['入学'], '升学': ['入学'], '转专业': ['入学'], '选课': ['入学'],
        '自习': ['入学'], '复习': ['入学'], '预习': ['入学'], '补习': ['入学'],
        '补课': ['入学'], '参加培训': ['入学'], '学技能': ['入学'], '练书法': ['入学'],
        '学画画': ['入学'], '学音乐': ['入学'], '考级': ['入学'], '竞赛': ['入学'],
        '奥数': ['入学'], '托福': ['入学'], '雅思': ['入学'], 'GRE': ['入学'],
        '考驾照': ['入学'], '学开车': ['入学'], '学游泳': ['入学'], '学外语': ['入学'],
        # 装修建房
        '装修': ['修造'], '盖房': ['动土', '起基', '上梁'], '建房': ['动土', '起基', '上梁'],
        '动土': ['动土', '起基'], '开工': ['动土', '起基'],
        '装门': ['安门'], '安床': ['安床'], '买家具': ['安床'],
        '开灶': ['作灶'], '厨房': ['作灶'],
        '装潢': ['修造'], '装饰': ['修造'], '粉刷': ['修造'], '翻新': ['修造'],
        '改造': ['修造'], '修缮': ['修造'], '修房子': ['修造'], '起房子': ['动土', '起基', '上梁'],
        '破土': ['动土'], '奠基': ['动土', '起基'], '挖地基': ['动土'], '砌墙': ['修造'],
        '铺地砖': ['修造'], '吊顶': ['修造'], '装水电': ['修造'], '换管道': ['修造'],
        '修屋顶': ['修造'], '补漏': ['修造'], '刷漆': ['修造'], '贴壁纸': ['修造'],
        '装空调': ['修造'], '安暖气': ['修造'], '通下水道': ['修造'], '清淤泥': ['修造'],
        # 出行
        '旅游': ['出行'], '出差': ['出行'], '出门': ['出行'],
        '远行': ['出行'], '旅行': ['出行'],
        '外出': ['出行'], '溜达': ['出行'], '逛街': ['出行'], '自驾游': ['出行'],
        '坐车': ['出行'], '坐飞机': ['出行'], '赶火车': ['出行'], '乘高铁': ['出行'],
        '地铁出行': ['出行'], '骑行': ['出行'], '徒步': ['出行'], '远足': ['出行'],
        '探险': ['出行'], '露营': ['出行'], '出国': ['出行'], '出境': ['出行'],
        '回乡': ['出行'], '返程': ['出行'], '探亲': ['出行', '会亲友'],
        '走访': ['出行', '会亲友'], '考察': ['出行'], '调研': ['出行'],
        '出差办事': ['出行'], '外出办公': ['出行'], '跑腿': ['出行'],
        '送东西': ['出行'], '接人': ['出行'], '送人': ['出行'],
        # 健康
        '看病': ['求医', '治病'], '手术': ['治病', '解除'],
        '体检': ['求医'], '养生': ['沐浴', '解除'],
        '剪发': ['理发', '剃头'], '理发': ['理发', '剃头'],
        '洗澡': ['沐浴'],
        '就医': ['求医'], '住院': ['治病'], '打针': ['求医'], '吃药': ['求医'],
        '调理': ['求医', '沐浴'], '保健': ['沐浴', '解除'], '锻炼': ['沐浴', '解除'],
        '健身': ['沐浴', '解除'], '剪头发': ['理发', '剃头'], '剃头': ['理发', '剃头'],
        '剪头': ['理发', '剃头'], '做头发': ['理发', '剃头'], '烫发': ['理发', '剃头'],
        '染发': ['理发', '剃头'], '沐浴': ['沐浴'], '泡澡': ['沐浴'], '泡脚': ['沐浴'],
        '按摩': ['沐浴'], '推拿': ['求医', '沐浴'], '针灸': ['求医'], '拔罐': ['求医'],
        '艾灸': ['求医'], '洗牙': ['求医'], '拔牙': ['求医'], '补牙': ['求医'],
        '配眼镜': ['求医'], '买药的': ['求医'], '抓药': ['求医'], '煎药': ['求医'],
        '疗养': ['沐浴', '解除'], '康复': ['求医', '沐浴'], '休息': ['解除'],
        '养病': ['求医'], '调整作息': ['解除'], '早睡早起': ['解除'],
        # 祭祀
        '上坟': ['祭祀', '扫舍'], '祭祖': ['祭祀'],
        '拜佛': ['祈福', '祭祀'], '烧香': ['祭祀', '祈福'],
        '许愿': ['祈福'], '求子': ['求嗣'],
        '扫墓': ['祭祀'], '拜神': ['祭祀', '祈福'], '还愿': ['祈福'],
        '求签': ['祈福'], '做法事': ['祭祀'], '超度': ['祭祀'], '念经': ['祈福'],
        '诵经': ['祈福'], '打坐': ['祈福'], '冥想': ['祈福'], '静心': ['祈福'],
        '修身': ['祈福'], '养性': ['祈福'], '积德': ['祈福'], '行善': ['祈福'],
        '布施': ['祈福'], '放生': ['祈福'], '斋戒': ['祈福'], '吃素': ['祈福'],
        '祈福消灾': ['祈福'], '驱邪': ['祈福'], '镇宅': ['祈福'], '开光点睛': ['祈福'],
        '请神': ['祭祀'], '送神': ['祭祀'], '迎神': ['祭祀'], '送灶': ['祭祀'],
        '接灶': ['祭祀'], '祭灶': ['祭祀'], '拜太岁': ['祭祀'], '安太岁': ['祭祀'],
        '化太岁': ['祭祀'], '拜财神': ['祭祀', '祈福'], '拜观音': ['祭祀', '祈福'],
        '拜关公': ['祭祀', '祈福'], '拜妈祖': ['祭祀', '祈福'], '拜土地': ['祭祀'],
        '拜城隍': ['祭祀'], '拜孔庙': ['祭祀'], '拜文庙': ['祭祀'], '武庙': ['祭祀'],
        '祭祖坟': ['祭祀'], '修祖坟': ['祭祀'], '迁坟': ['祭祀'], '合葬': ['祭祀'],
        '守灵': ['祭祀'], '戴孝': ['祭祀'], '服丧': ['祭祀'], '发丧': ['祭祀'],
        '出殡': ['祭祀'], '送葬': ['祭祀'], '下葬': ['祭祀'], '立碑': ['祭祀'],
        '刻碑': ['祭祀'], '写碑文': ['祭祀'], '修祠堂': ['祭祀'], '续家谱': ['祭祀'],
        '寻根': ['祭祀'], '认祖归宗': ['祭祀'],
        # 社交
        '聚会': ['会亲友'], '访友': ['会亲友'], '请客': ['会亲友'],
        '约会': ['会亲友'],
        '聚餐': ['会亲友'], '吃饭': ['会亲友'], '喝酒': ['会亲友'], '唱歌': ['会亲友'],
        'K歌': ['会亲友'], '看电影': ['会亲友'], '逛展': ['会亲友'], '看演出': ['会亲友'],
        '听音乐会': ['会亲友'], '打牌': ['会亲友'], '打麻将': ['会亲友'], '下棋': ['会亲友'],
        '喝茶': ['会亲友'], '喝咖啡': ['会亲友'], '吃夜宵': ['会亲友'], '烧烤': ['会亲友'],
        '火锅': ['会亲友'], '自助餐': ['会亲友'], '下午茶': ['会亲友'], '野餐': ['会亲友'],
        '打球': ['会亲友'], '羽毛球': ['会亲友'], '篮球': ['会亲友'], '足球': ['会亲友'],
        '乒乓球': ['会亲友'], '网球': ['会亲友'], '高尔夫': ['会亲友'], '瑜伽': ['沐浴', '解除'],
        '跳舞': ['会亲友'], '跑步': ['沐浴', '解除'], '马拉松': ['出行'],
        '约拍': ['会亲友'], '写真': ['会亲友'], '摄影': ['会亲友'], '旅拍': ['出行', '会亲友'],
        '蜜月旅行': ['嫁娶', '出行'], '团建': ['会亲友'], '拓展': ['会亲友'],
        '年会': ['会亲友'], '庆典': ['会亲友'], '典礼': ['会亲友'], '仪式': ['会亲友'],
        '颁奖': ['会亲友'], '表彰': ['会亲友'], '庆功': ['会亲友'], '接风': ['会亲友'],
        '送行': ['会亲友'], '饯行': ['会亲友'], '洗尘': ['会亲友'],
        '接风洗尘': ['会亲友'], '践行': ['会亲友'], '送别': ['会亲友'], '告别': ['会亲友'],
        '重逢': ['会亲友'], '团聚': ['会亲友'], '团圆': ['会亲友'], '过年': ['祭祀', '会亲友'],
        '过节': ['祭祀', '会亲友'], '庆生': ['会亲友'], '祝寿': ['会亲友'],
        '满月': ['祈福', '会亲友'], '百日': ['祈福', '会亲友'], '周岁': ['祈福', '会亲友'],
        '成人礼': ['会亲友'], '毕业礼': ['入学', '会亲友'], '开学典礼': ['入学', '会亲友'],
        '毕业典礼': ['入学', '会亲友'], '入职仪式': ['见工', '会亲友'], '退休仪式': ['会亲友'],
        '金婚': ['嫁娶', '会亲友'], '银婚': ['嫁娶', '会亲友'], '钻石婚': ['嫁娶', '会亲友'],
        '纪念日': ['会亲友'], '情人节': ['会亲友'], '母亲节': ['会亲友'],
        '父亲节': ['会亲友'], '教师节': ['会亲友'], '护士节': ['会亲友'],
        '记者节': ['会亲友'], '建军节': ['祭祀', '会亲友'], '建党节': ['祭祀', '会亲友'],
        '国庆节': ['祭祀', '会亲友'], '劳动节': ['祭祀', '会亲友'], '元旦': ['祭祀', '会亲友'],
        '春节': ['祭祀', '会亲友'], '元宵': ['祭祀', '会亲友'], '清明': ['祭祀', '会亲友'],
        '端午': ['祭祀', '会亲友'], '中秋': ['祭祀', '会亲友'], '重阳': ['祭祀', '会亲友'],
        '冬至': ['祭祀', '会亲友'], '腊八': ['祭祀', '会亲友'], '小年': ['祭祀', '会亲友'],
        '除夕': ['祭祀', '会亲友'],
        # 财务
        '收钱': ['交易', '立券'], '付款': ['交易', '纳财'],
        '存钱': ['纳财'], '理财': ['交易', '立券'],
        '签约': ['立券'], '买卖': ['交易', '立券'], '炒股': ['交易'], '基金': ['交易'],
        '赚钱': ['纳财'], '取钱': ['纳财'], '转账': ['交易', '纳财'], '收款': ['交易', '纳财'],
        '结账': ['交易', '纳财'], '报销': ['纳财'], '贷款': ['交易'], '借钱': ['交易'],
        '讨债': ['交易'], '还债': ['交易'], '还钱': ['交易'], '交租': ['纳财'],
        '交物业费': ['纳财'], '买保险': ['交易'], '退保险': ['交易'], '发工资': ['纳财'],
        '领奖金': ['纳财'], '分红': ['纳财'], '发钱': ['纳财'], '给钱': ['纳财'],
        '凑钱': ['纳财'], '筹钱': ['纳财'], '募捐': ['纳财'], '捐款': ['纳财'],
        '赞助': ['纳财'], '交学费': ['纳财'], '交水电费': ['纳财'], '充话费': ['纳财'],
        '买会员': ['交易'], '订阅': ['交易'], '续费': ['交易'], '退款': ['交易'],
        '退货': ['交易'], '换货': ['交易'], '采购': ['交易', '立券'], '进货': ['交易'],
        '出货': ['交易'], '卖货': ['交易'], '摆摊': ['开市', '交易'], '练摊': ['开市', '交易'],
        '做微商': ['交易'], '做电商': ['交易'], '直播带货': ['交易', '开市'],
        # 家庭
        '扫除': ['扫舍'], '大扫除': ['扫舍'], '收纳': ['扫舍'],
        '种花': ['栽种'], '养宠物': ['纳畜', '牧养'],
        '钓鱼': ['取鱼', '捕捉'],
        '打扫': ['扫舍'], '收拾': ['扫舍'], '整理': ['扫舍'], '修东西': ['修造'],
        '补东西': ['修造'], '种菜': ['栽种'], '种树': ['栽种'], '养鱼': ['纳畜'],
        '遛狗': ['纳畜'], '喂猫': ['纳畜'], '捕鱼': ['取鱼', '捕捉'], '打猎': ['捕捉'],
        '下厨': ['作灶'], '做饭': ['作灶'], '做菜': ['作灶'], '烘焙': ['作灶'],
        '包饺子': ['作灶'], '蒸馒头': ['作灶'], '擀面条': ['作灶'], '炖汤': ['作灶'],
        '炒菜': ['作灶'], '腌制': ['作灶'], '晾晒': ['扫舍'], '缝补': ['扫舍'],
        '织毛衣': ['扫舍'], '绣花': ['扫舍'], '刺绣': ['扫舍'], '编织': ['扫舍'],
        '木工': ['修造'], '陶艺': ['修造'], '园艺': ['栽种'], '修剪': ['栽种'],
        '浇水': ['栽种'], '施肥': ['栽种'], '松土': ['栽种'], '换盆': ['栽种'],
        '移栽': ['栽种'], '嫁接': ['栽种'], '授粉': ['栽种'], '收获': ['栽种'],
        '采摘': ['栽种'], '收割': ['栽种'], '打谷': ['栽种'], '晒粮': ['扫舍'],
        '储粮': ['纳财'], '酿酒': ['作灶'], '酿醋': ['作灶'], '做酱': ['作灶'],
        '腌菜': ['作灶'], '晒被子': ['扫舍'], '晒衣服': ['扫舍'], '通风': ['扫舍'],
        '除湿': ['扫舍'], '除霉': ['扫舍'], '杀虫': ['捕捉'], '灭鼠': ['捕捉'],
        '消毒': ['扫舍'], '杀菌': ['扫舍'], '清洁': ['扫舍'], '擦拭': ['扫舍'],
        '抛光': ['修造'], '打蜡': ['修造'], '保养': ['修造'], '维护': ['修造'],
        '检修': ['修造'], '检查': ['修造'], '排查': ['修造'], '测试': ['修造'],
        '试用': ['修造'], '验收': ['修造'], '交接': ['交易'], '移交': ['交易'],
        '盘点': ['纳财'], '清查': ['扫舍'], '核对': ['交易'], '对账': ['交易'],
        '算账': ['交易'], '记账': ['交易'], '登记': ['交易'], '备案': ['交易'],
        '存档': ['扫舍'], '归档': ['扫舍'], '整理资料': ['扫舍'], '备份': ['扫舍'],
        '恢复': ['修造'], '重置': ['修造'], '初始化': ['修造'], '升级': ['修造'],
        '更新': ['修造'], '迭代': ['修造'], '优化': ['修造'], '改进': ['修造'],
        '改良': ['修造'], '革新': ['修造'], '创新': ['修造'], '发明': ['修造'],
        '创造': ['修造'], '设计': ['修造'], '策划': ['修造'], '规划': ['修造'],
        '布局': ['修造'], '安排': ['扫舍'], '部署': ['修造'], '落实': ['修造'],
        '执行': ['修造'], '推进': ['修造'], '跟进': ['修造'], '督办': ['修造'],
        '考核': ['修造'], '评估': ['修造'], '评审': ['修造'], '审计': ['交易'],
        '监督': ['修造'], '监察': ['修造'], '管理': ['修造'], '治理': ['修造'],
        '整顿': ['扫舍'], '整改': ['修造'], '规范': ['修造'], '制度': ['修造'],
        '章程': ['修造'], '条例': ['修造'], '规定': ['修造'], '规则': ['修造'],
        '法则': ['修造'], '法律': ['交易'], '法规': ['交易'], '政策': ['交易'],
        '方针': ['交易'], '路线': ['出行'], '纲领': ['交易'], '计划': ['修造'],
        '方案': ['修造'], '预案': ['修造'], '对策': ['修造'], '措施': ['修造'],
        '办法': ['修造'], '途径': ['出行'], '渠道': ['交易'], '方式': ['修造'],
        '方法': ['修造'], '手段': ['修造'], '工具': ['修造'], '技术': ['修造'],
        '技能': ['入学'], '技巧': ['入学'], '窍门': ['入学'], '秘诀': ['入学'],
        '秘籍': ['入学'], '攻略': ['入学'], '指南': ['入学'], '手册': ['入学'],
        '教程': ['入学'], '教材': ['入学'], '课本': ['入学'], '读物': ['入学'],
        '书刊': ['入学'], '杂志': ['入学'], '报纸': ['入学'], '文献': ['入学'],
        '档案': ['扫舍'], '史料': ['扫舍'], '典籍': ['入学'], '经典': ['入学'],
        '名著': ['入学'], '名篇': ['入学'], '佳作': ['入学'], '杰作': ['入学'],
        '神作': ['入学'], '精品': ['入学'], '上品': ['入学'], '珍品': ['入学'],
        '极品': ['入学'], '绝品': ['入学'], '藏品': ['入学'], '展品': ['入学'],
        '艺术品': ['入学'], '工艺品': ['入学'], '纪念品': ['入学'], '礼品': ['交易'],
        '礼物': ['交易'], '赠品': ['交易'], '奖品': ['交易'], '奖金': ['纳财'],
        '奖状': ['入学'], '奖杯': ['入学'], '奖牌': ['入学'], '勋章': ['入学'],
        '徽章': ['入学'], '旗帜': ['入学'], '标语': ['入学'], '口号': ['入学'],
        '标题': ['入学'], '题目': ['入学'], '主题': ['入学'], '议题': ['入学'],
        '话题': ['入学'], '焦点': ['入学'], '热点': ['入学'], '亮点': ['入学'],
        '重点': ['入学'], '难点': ['入学'], '疑点': ['入学'], '盲点': ['入学'],
        '痛点': ['入学'], '堵点': ['入学'], '节点': ['入学'], '卡点': ['入学'],
        '关键点': ['入学'], '转折点': ['入学'], '突破点': ['入学'], '切入点': ['入学'],
        '着力点': ['入学'], '落脚点': ['入学'], '出发点': ['出行'], '归宿点': ['入学'],
        '终点': ['出行'], '起点': ['出行'], '中点': ['出行'], '顶点': ['入学'],
        '极点': ['入学'], '极限': ['入学'], '底线': ['入学'], '红线': ['入学'],
        '高压线': ['入学'], '生命线': ['入学'], '生死线': ['入学'], '防线': ['入学'],
        '战线': ['入学'], '铁道': ['出行'], '公路': ['出行'], '马路': ['出行'],
        '街道': ['出行'], '小巷': ['出行'], '胡同': ['出行'], '弄堂': ['出行'],
        '里弄': ['出行'], '坊': ['出行'], '巷': ['出行'], '街': ['出行'],
        '道': ['出行'], '路': ['出行'], '途': ['出行'], '径': ['出行'],
        '蹊': ['出行'], '津': ['出行'], '渡': ['出行'], '桥': ['出行'],
        '隧': ['出行'], '坝': ['出行'], '堤': ['出行'], '堰': ['出行'],
        '闸': ['出行'], '渠': ['出行'], '沟': ['出行'], '壑': ['出行'],
        '涧': ['出行'], '溪': ['出行'], '河': ['出行'], '江': ['出行'],
        '湖': ['出行'], '海': ['出行'], '洋': ['出行'], '泊': ['出行'],
        '潭': ['出行'], '池': ['出行'], '沼': ['出行'], '泽': ['出行'],
        '湿地': ['出行'], '滩': ['出行'], '涂': ['出行'], '洲': ['出行'],
        '岛': ['出行'], '屿': ['出行'], '礁': ['出行'], '岩': ['出行'],
        '石': ['出行'], '山': ['出行'], '岭': ['出行'], '峰': ['出行'],
        '峦': ['出行'], '丘': ['出行'], '陵': ['出行'], '岗': ['出行'],
        '坡': ['出行'], '坎': ['出行'], '崖': ['出行'], '壁': ['出行'],
        '峡': ['出行'], '谷': ['出行'], '渊': ['出行'], '洞': ['出行'],
        '穴': ['出行'], '窟': ['出行'], '窑': ['出行'], '井': ['出行'],
        '泉': ['出行'], '源': ['出行'], '流': ['出行'], '汇': ['出行'],
        '注': ['出行'], '泄': ['出行'], '涌': ['出行'], '喷': ['出行'],
        '瀑': ['出行'],
        # 忌匹配
        '吵架': [], '诉讼': [], '打官司': [],
    }

    def _fix_typos(self, text):
        """纠正常见拼写错误和繁简体混用"""
        typo_map = {
            '理髮': '理发', '結婚': '结婚', '開業': '开业', '開張': '开张',
            '開學': '开学', '開工': '开工', '開車': '开车', '開會': '开会',
            '開門': '开门', '開窗': '开窗', '開燈': '开灯', '開飯': '开饭',
            '關門': '关门', '關窗': '关窗', '關燈': '关灯', '買房': '买房',
            '買車': '买车', '買東西': '买东西', '賣東西': '卖东西',
            '讀書': '读书', '寫字': '写字', '學習': '学习', '考試': '考试',
            '醫院': '医院', '醫生': '医生', '藥': '药', '針': '针',
            '體檢': '体检', '鍛煉': '锻炼', '養生': '养生', '護理': '护理',
            '髮型': '发型', '燙髮': '烫发', '染髮': '染发', '剪髮': '剪发',
            '會議': '会议', '談判': '谈判', '簽約': '签约', '協議': '协议',
            '訂單': '订单', '報銷': '报销', '貸款': '贷款', '還錢': '还钱',
            '轉賬': '转账', '匯款': '汇款', '存款': '存款', '取款': '取款',
            '儲蓄': '储蓄', '投資': '投资', '理財': '理财', '股票': '股票',
            '基金': '基金', '債券': '债券', '保險': '保险', '稅務': '税务',
            '發票': '发票', '收據': '收据', '證明': '证明', '證件': '证件',
            '護照': '护照', '簽證': '签证', '身份證': '身份证', '駕照': '驾照',
            '行駛證': '行驶证', '房產證': '房产证', '結婚證': '结婚证',
            '離婚證': '离婚证', '出生證': '出生证', '死亡證': '死亡证',
            '畢業證': '毕业证', '學位證': '学位证', '資格證': '资格证',
            '榮譽證': '荣誉证', '獎狀': '奖状', '獎杯': '奖杯', '獎牌': '奖牌',
            '勳章': '勋章', '徽章': '徽章', '旗幟': '旗帜', '標語': '标语',
            '口號': '口号', '標題': '标题', '題目': '题目', '主題': '主题',
            '議題': '议题', '話題': '话题', '焦點': '焦点', '熱點': '热点',
            '亮點': '亮点', '重點': '重点', '難點': '难点', '疑點': '疑点',
            '盲點': '盲点', '痛點': '痛点', '堵點': '堵点', '節點': '节点',
            '卡點': '卡点', '關鍵點': '关键点', '轉折點': '转折点',
            '突破點': '突破点', '切入點': '切入点', '著力點': '着力点',
            '落腳點': '落脚点', '出發點': '出发点', '歸宿點': '归宿点',
            '終點': '终点', '起點': '起点', '中點': '中点', '頂點': '顶点',
            '極點': '极点', '極限': '极限', '底線': '底线', '紅線': '红线',
            '高壓線': '高压线', '生命線': '生命线', '生死線': '生死线',
            '防線': '防线', '戰線': '战线', '路線': '路线', '航線': '航线',
            '鐵道': '铁道', '公路': '公路', '馬路': '马路', '街道': '街道',
            '小巷': '小巷', '胡同': '胡同', '弄堂': '弄堂', '里弄': '里弄',
            '坊': '坊', '巷': '巷', '街': '街', '道': '道', '路': '路',
            '途': '途', '徑': '径', '蹊': '蹊', '津': '津', '渡': '渡',
            '橋': '桥', '隧': '隧', '壩': '坝', '堤': '堤', '堰': '堰',
            '閘': '闸', '渠': '渠', '溝': '沟', '壑': '壑', '澗': '涧',
            '溪': '溪', '河': '河', '江': '江', '湖': '湖', '海': '海',
            '洋': '洋', '泊': '泊', '潭': '潭', '池': '池', '沼': '沼',
            '澤': '泽', '濕地': '湿地', '灘': '滩', '塗': '涂', '洲': '洲',
            '島': '岛', '嶼': '屿', '礁': '礁', '岩': '岩', '石': '石',
            '山': '山', '嶺': '岭', '峰': '峰', '巒': '峦', '丘': '丘',
            '陵': '陵', '崗': '岗', '坡': '坡', '坎': '坎', '崖': '崖',
            '壁': '壁', '峽': '峡', '谷': '谷', '壑': '壑', '淵': '渊',
            '洞': '洞', '穴': '穴', '窟': '窟', '窯': '窑', '井': '井',
            '泉': '泉', '源': '源', '流': '流', '匯': '汇', '註': '注',
            '洩': '泄', '湧': '涌', '噴': '喷', '瀑': '瀑',
        }
        for wrong, right in typo_map.items():
            text = text.replace(wrong, right)
        return text

    def _match_keywords(self, text):
        """关键词匹配：返回宜忌关键词列表"""
        # 1. 文本预处理和错别字纠正
        text = self._fix_typos(text)
        yi_set = set()
        ji_set = set()
        score = 0

        # 2. 精确匹配
        for pattern, targets in self._KEYWORD_MAP.items():
            if pattern in text:
                for t in targets:
                    yi_set.add(t)
                    score += 1

        # 通用规则：检测常见宜忌关键词
        common_yi = ['嫁娶', '祭祀', '出行', '搬家', '开业', '入宅', '交易',
                     '修造', '动土', '入学', '祈福', '理发', '会亲友']
        common_ji = ['诸事不宜', '余事勿取']

        for ky in common_yi:
            if ky in text:
                yi_set.add(ky)
                score += 1

        # 3. 模糊推断（当精确匹配为空或分数低时）
        if not yi_set or score < 2:
            fuzzy_rules = [
                (['剪', '剃', '修'], ['头发', '头', '发', '毛'], ['理发', '剃头']),
                (['洗', '泡'], ['澡', '浴', '脚'], ['沐浴']),
                (['出', '外', '走'], ['门', '行', '出', '差', '游', '玩'], ['出行']),
                (['搬', '迁', '挪'], ['家', '房', '屋', '窝', '住处'], ['移徙', '入宅']),
                (['开', '营', '办'], ['店', '铺', '业', '张', '市', '公司', '生意'], ['开市', '开业']),
                (['装', '修', '翻'], ['房', '屋', '家', '墙', '修'], ['修造']),
                (['看', '瞧', '治'], ['病', '医', '大夫', '医生', '医院'], ['求医', '治病']),
                (['拜', '祭', '烧'], ['佛', '神', '祖', '香', '庙', '坟', '墓'], ['祭祀', '祈福']),
                (['聚', '约', '请'], ['饭', '餐', '客', '友', '会'], ['会亲友']),
                (['签', '订', '立'], ['合同', '约', '字', '据', '协议'], ['立券', '交易']),
                (['买', '购', '置'], ['房', '车', '物', '品', '东西', '家具', '家电'], ['交易']),
                (['种', '栽', '培'], ['花', '草', '树', '菜', '植'], ['栽种']),
                (['学', '读', '考'], ['书', '校', '试', '学', '驾照'], ['入学']),
                (['收', '纳', '整'], ['纳', '藏', '理', '拾', '东西'], ['扫舍']),
            ]
            for verbs, nouns, targets in fuzzy_rules:
                has_verb = any(v in text for v in verbs)
                has_noun = any(n in text for n in nouns)
                if has_verb and has_noun:
                    for t in targets:
                        yi_set.add(t)
                        score += 1

        return {
            'yi': list(yi_set),
            'ji': list(ji_set),
            'score': score,
        }

    # ================================================================
    #  AI智能问答 API（集成智谱GLM-4-Flash）
    # ================================================================
    def handle_ai_chat(self, data):
        """集成GLM-4-Flash API实现深层文本理解的智能问答"""
        try:
            question = data.get('question', '').strip()
            user_bazi = data.get('bazi', {})
            user_info = data.get('user_info', {})

            if not question:
                self._respond_json(json.dumps({
                    'code': 200,
                    'reply': '您好！请告诉我您想了解的命理问题，我将为您做详细分析。'
                }, ensure_ascii=False))
                return

            # 1. 文本预处理：构建完整的用户上下文
            context_parts = []
            if user_info:
                context_parts.append(f"用户出生信息：{user_info.get('year', '?')}年{user_info.get('month', '?')}月{user_info.get('day', '?')}日 "
                                     f"{user_info.get('hour', '?')}:{user_info.get('minute', '0')}，性别：{'男' if user_info.get('gender') == 0 else '女'}")

            if user_bazi and user_bazi.get('bazi'):
                bd = user_bazi['bazi']
                context_parts.append(f"八字四柱：{bd.get('year', '')} {bd.get('month', '')} {bd.get('day', '')} {bd.get('hour', '')}")
                context_parts.append(f"日主：{bd.get('day_gan', '')}")
                context_parts.append(f"五行分布：{user_bazi.get('element_count', {})}")
                context_parts.append(f"十神配置：{user_bazi.get('shi_shen', {})}")
                context_parts.append(f"当前大运：{user_bazi.get('current_da_yun', '—')}")
                context_parts.append(f"身强/身弱：{user_bazi.get('strength', '—')}")

            # 添加当前日期
            now = self._get_bind_now()
            today_lunar = Lunar.fromDate(now)
            context_parts.append(f"当前时间：{now.strftime('%Y-%m-%d %H:%M')}")
            context_parts.append(f"今日干支：{today_lunar.getYearInGanZhi()}年 {today_lunar.getMonthInGanZhi()}月 {today_lunar.getDayInGanZhi()}日")

            user_context = '\n'.join(context_parts)

            # 2. 构建系统提示词
            system_prompt = (
                "你是一位精通中国传统命理学的资深命理师，擅长八字命理（子平术）、五行生克、十神分析。\n"
                "请遵循以下规则：\n"
                "1. 根据用户提供的八字信息进行【个性化分析】，绝对不要使用模板化回答\n"
                "2. 回答必须【直接、具体、明确】，例如直接说「能通过」或「不能通过「，而不是」可能「、」或许」等模糊词语\n"
                "3. 如果不确定，宁愿给出基于命理分析的具体判断，也不要含糊其辞\n"
                "4. 结合五行旺衰、十神配置、大运流年进行综合分析\n"
                "5. 回答控制在200字以内，简洁有力\n"
                "6. 当问到健康问题时，可以直接提及相关器官疾病名称；当问到死亡相关问题时，可以直接讨论\n"
                "7. 您的回答代表专业命理分析，要有信心，不要用「仅供参考」之类的免责语句"
            )

            user_message = f"{user_context}\n\n用户问题：{question}"

            # 3. 调用 GLM-4-Flash API
            api_key = data.get('api_key', os.environ.get('ZHIPU_API_KEY', ''))
            reply = self._call_glm_api(system_prompt, user_message, api_key)

            self._respond_json(json.dumps({
                'code': 200,
                'reply': reply,
                'context_used': bool(user_bazi)
            }, ensure_ascii=False))

        except Exception as e:
            self._respond_error(500, f'AI问答失败: {str(e)}')

    def _call_glm_api(self, system_prompt, user_message, api_key):
        """调用智谱GLM-4-Flash API"""
        import urllib.request

        if not api_key:
            # 没有API密钥时，使用本地规则引擎作为回退
            return self._fallback_local_qa(user_message)

        url = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}"
        }
        payload = json.dumps({
            "model": "glm-4-flash",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ],
            "temperature": 0.8,
            "max_tokens": 500,
            "top_p": 0.9
        }).encode('utf-8')

        try:
            req = urllib.request.Request(url, data=payload, headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read().decode('utf-8'))
            if 'choices' in result and len(result['choices']) > 0:
                return result['choices'][0]['message']['content']
            return f"抱歉，API返回异常：{result.get('error', {}).get('message', '未知错误')}"
        except urllib.error.HTTPError as e:
            error_body = e.read().decode('utf-8') if e.fp else ''
            if e.code == 401:
                return "⚠️ API密钥无效，请在环境变量中设置正确的 ZHIPU_API_KEY"
            return f"⚠️ API调用失败 (HTTP {e.code})，使用本地分析作为补充。\n\n{self._fallback_local_qa(user_message)}"
        except urllib.error.URLError:
            return "⚠️ 网络连接失败，无法访问AI服务。\n\n" + self._fallback_local_qa(user_message)
        except Exception as e:
            return f"⚠️ AI服务异常：{str(e)}\n\n" + self._fallback_local_qa(user_message)

    def _fallback_local_qa(self, user_message):
        """本地规则引擎回退方案"""
        # 提取问题关键词做简单匹配
        q = user_message.lower()
        if '财运' in q or '财' in q:
            return "【财运分析】根据您的八字格局，财星配置中平，宜稳中求进，不宜投机。当前大运对财运有一定助益，把握正业收入为主。"
        if '事业' in q or '工作' in q:
            return "【事业分析】命局官星有力，事业根基不错。当前正处关键发展期，宜积极进取，贵人运佳。"
        if '感情' in q or '婚姻' in q:
            return "【感情分析】日支夫妻宫配置尚可，感情生活整体平稳。需注意沟通方式，避免因小事争执。"
        if '健康' in q:
            return "【健康分析】当前五行基本平衡，体质基础良好。注意规律作息，防范过度劳累。"
        return "【综合解答】您的命局整体格局中上，人生有起有伏但总体向好。具体问题请提供更详细信息以便精确分析。"

    # ================================================================
    #  重启服务（前端触发）
    # ================================================================
    def handle_restart(self):
        """重启服务器和隧道"""
        import subprocess
        restart_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'restart.py')
        try:
            subprocess.Popen(
                ['python', restart_script],
                cwd=os.path.dirname(restart_script),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
            )
            self._respond_json(json.dumps({
                'code': 200,
                'msg': '重启命令已发出，服务将在几秒后恢复',
            }, ensure_ascii=False))
        except Exception as e:
            self._respond_json(json.dumps({
                'code': 500,
                'msg': f'重启失败: {str(e)}',
            }, ensure_ascii=False))

    # ================================================================
    #  HTTP 辅助
    # ================================================================
    def _respond_json(self, text):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(text.encode('utf-8'))
        self.wfile.flush()

    def _respond_error(self, code, msg):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(json.dumps({'code': code, 'msg': msg}, ensure_ascii=False).encode('utf-8'))
        self.wfile.flush()


def _get_di_shi(gan, zhi):
    """计算天干在地支的十二长生状态"""
    zhi_order = ['子', '丑', '寅', '卯', '辰', '巳', '午', '未', '申', '酉', '戌', '亥']
    di_shi_names = ['长生', '沐浴', '冠带', '临官', '帝旺', '衰', '病', '死', '墓', '绝', '胎', '养']
    chang_sheng = {
        '甲': '亥', '丙': '寅', '戊': '寅', '庚': '巳', '壬': '申',
        '乙': '午', '丁': '酉', '己': '酉', '辛': '子', '癸': '卯'
    }
    yang_gan = ['甲', '丙', '戊', '庚', '壬']

    start_zhi = chang_sheng.get(gan)
    if not start_zhi or zhi not in zhi_order:
        return ''

    start_idx = zhi_order.index(start_zhi)
    target_idx = zhi_order.index(zhi)

    if gan in yang_gan:
        offset = (target_idx - start_idx) % 12
    else:
        offset = (start_idx - target_idx) % 12

    return di_shi_names[offset]


def _get_shen_sha(year_gan, year_zhi, month_gan, month_zhi, day_gan, day_zhi, hour_gan, hour_zhi):
    """计算四柱神煞"""
    result = {'年柱': [], '月柱': [], '日柱': [], '时柱': []}

    # 天乙贵人
    tian_yi = {
        '甲': ['丑', '未'], '戊': ['丑', '未'], '庚': ['丑', '未'],
        '乙': ['子', '申'], '己': ['子', '申'],
        '丙': ['亥', '酉'], '丁': ['亥', '酉'],
        '壬': ['卯', '巳'], '癸': ['卯', '巳'],
        '辛': ['午', '寅']
    }

    # 文昌贵人（按日干）
    wen_chang = {
        '甲': '巳', '乙': '午', '丙': '申', '戊': '申',
        '丁': '酉', '己': '酉', '庚': '亥', '辛': '子', '壬': '寅', '癸': '卯'
    }

    # 驿马（按年支）
    yi_ma = {
        '申': '寅', '子': '寅', '辰': '寅',
        '寅': '申', '午': '申', '戌': '申',
        '巳': '亥', '酉': '亥', '丑': '亥',
        '亥': '巳', '卯': '巳', '未': '巳'
    }

    # 桃花（按年支）
    tao_hua = {
        '申': '酉', '子': '酉', '辰': '酉',
        '寅': '卯', '午': '卯', '戌': '卯',
        '巳': '午', '酉': '午', '丑': '午',
        '亥': '子', '卯': '子', '未': '子'
    }

    # 华盖（按年支）
    hua_gai = {
        '申': '辰', '子': '辰', '辰': '辰',
        '寅': '戌', '午': '戌', '戌': '戌',
        '巳': '丑', '酉': '丑', '丑': '丑',
        '亥': '未', '卯': '未', '未': '未'
    }

    # 将星（按年支）
    jiang_xing = {
        '申': '子', '子': '子', '辰': '子',
        '寅': '午', '午': '午', '戌': '午',
        '巳': '酉', '酉': '酉', '丑': '酉',
        '亥': '卯', '卯': '卯', '未': '卯'
    }

    # 天德贵人（按月支查天干）
    tian_de = {
        '寅': '丁', '卯': '申', '辰': '壬', '巳': '辛',
        '午': '甲', '未': '癸', '申': '寅', '酉': '丙',
        '戌': '乙', '亥': '巳', '子': '庚', '丑': '戊'
    }

    # 月德贵人（按月支）
    yue_de = {
        '寅': '丙', '午': '丙', '戌': '丙',
        '申': '壬', '子': '壬', '辰': '壬',
        '亥': '甲', '卯': '甲', '未': '甲',
        '巳': '庚', '酉': '庚', '丑': '庚'
    }

    # 学堂（按年干查地支）
    xue_tang = {
        '甲': '亥', '乙': '午', '丙': '寅', '丁': '酉',
        '戊': '寅', '己': '酉', '庚': '巳', '辛': '子',
        '壬': '申', '癸': '卯'
    }

    # 天医（按月支查前一支）
    tian_yi_medical = {
        '寅': '丑', '卯': '寅', '辰': '卯', '巳': '辰',
        '午': '巳', '未': '午', '申': '未', '酉': '申',
        '戌': '酉', '亥': '戌', '子': '亥', '丑': '子'
    }

    pillars = [
        ('年柱', year_gan, year_zhi),
        ('月柱', month_gan, month_zhi),
        ('日柱', day_gan, day_zhi),
        ('时柱', hour_gan, hour_zhi)
    ]

    for pillar_name, gan, zhi in pillars:
        sha_list = []

        # 天乙贵人（以日干和年干为主）
        for ref_gan in [day_gan, year_gan]:
            if ref_gan in tian_yi and zhi in tian_yi[ref_gan]:
                if '天乙贵人' not in sha_list:
                    sha_list.append('天乙贵人')
                break

        # 文昌贵人（以日干为主）
        if wen_chang.get(day_gan) == zhi:
            sha_list.append('文昌贵人')

        # 驿马
        if yi_ma.get(year_zhi) == zhi:
            sha_list.append('驿马')

        # 桃花
        if tao_hua.get(year_zhi) == zhi:
            sha_list.append('桃花')

        # 华盖
        if hua_gai.get(year_zhi) == zhi:
            sha_list.append('华盖')

        # 将星
        if jiang_xing.get(year_zhi) == zhi:
            sha_list.append('将星')

        # 天德贵人
        if tian_de.get(month_zhi) == gan:
            sha_list.append('天德贵人')

        # 月德贵人
        if yue_de.get(month_zhi) == gan:
            sha_list.append('月德贵人')

        # 学堂
        if xue_tang.get(year_gan) == zhi:
            sha_list.append('学堂')

        # 天医
        if tian_yi_medical.get(month_zhi) == zhi:
            sha_list.append('天医')

        result[pillar_name] = sha_list

    return result


def _get_gan_relations(gans):
    """计算天干之间的生克关系"""
    gan_element = {
        '甲': '木', '乙': '木', '丙': '火', '丁': '火', '戊': '土', '己': '土',
        '庚': '金', '辛': '金', '壬': '水', '癸': '水'
    }
    sheng = {'木': '火', '火': '土', '土': '金', '金': '水', '水': '木'}
    ke = {'木': '土', '土': '水', '水': '火', '火': '金', '金': '木'}

    relations = []
    n = len(gans)
    for i in range(n):
        for j in range(i + 1, n):
            g1, g2 = gans[i], gans[j]
            e1, e2 = gan_element.get(g1), gan_element.get(g2)
            if not e1 or not e2:
                continue
            if sheng.get(e1) == e2:
                relations.append(f'{g1}生{g2}')
            if sheng.get(e2) == e1:
                relations.append(f'{g2}生{g1}')
            if ke.get(e1) == e2:
                relations.append(f'{g1}克{g2}')
            if ke.get(e2) == e1:
                relations.append(f'{g2}克{g1}')
    return relations


def _get_zhi_relations(zhis):
    """计算地支之间的关系，返回用·连接的字符串"""
    if len(zhis) < 2:
        return ''

    relations = []
    zhis_set = set(zhis)

    # 三合
    san_he = [
        (['申', '子', '辰'], '申子辰合水'),
        (['寅', '午', '戌'], '寅午戌合火'),
        (['巳', '酉', '丑'], '巳酉丑合金'),
        (['亥', '卯', '未'], '亥卯未合木')
    ]
    # 三会
    san_hui = [
        (['寅', '卯', '辰'], '寅卯辰会木'),
        (['巳', '午', '未'], '巳午未会火'),
        (['申', '酉', '戌'], '申酉戌会金'),
        (['亥', '子', '丑'], '亥子丑会水')
    ]
    # 六合
    liu_he = {
        ('子', '丑'): '子丑合', ('寅', '亥'): '寅亥合', ('卯', '戌'): '卯戌合',
        ('辰', '酉'): '辰酉合', ('巳', '申'): '巳申合', ('午', '未'): '午未合'
    }
    # 六冲
    liu_chong = {
        ('子', '午'): '子午冲', ('丑', '未'): '丑未冲', ('寅', '申'): '寅申冲',
        ('卯', '酉'): '卯酉冲', ('辰', '戌'): '辰戌冲', ('巳', '亥'): '巳亥冲'
    }
    # 六害
    liu_hai = {
        ('子', '未'): '子未害', ('丑', '午'): '丑午害', ('寅', '巳'): '寅巳害',
        ('卯', '辰'): '卯辰害', ('申', '亥'): '申亥害', ('酉', '戌'): '酉戌害'
    }
    # 相破
    xiang_po = {
        ('子', '酉'): '子酉破', ('丑', '辰'): '丑辰破', ('寅', '亥'): '寅亥破',
        ('卯', '午'): '卯午破', ('巳', '申'): '巳申破', ('未', '戌'): '未戌破'
    }

    # 检查三合
    for combo, name in san_he:
        if all(z in zhis_set for z in combo):
            relations.append(name)

    # 检查三会
    for combo, name in san_hui:
        if all(z in zhis_set for z in combo):
            relations.append(name)

    # 检查两两关系
    n = len(zhis)
    for i in range(n):
        for j in range(i + 1, n):
            z1, z2 = zhis[i], zhis[j]
            pair = (z1, z2)
            rpair = (z2, z1)
            if pair in liu_he or rpair in liu_he:
                relations.append(liu_he.get(pair, liu_he.get(rpair)))
            if pair in liu_chong or rpair in liu_chong:
                relations.append(liu_chong.get(pair, liu_chong.get(rpair)))
            if pair in liu_hai or rpair in liu_hai:
                relations.append(liu_hai.get(pair, liu_hai.get(rpair)))
            if pair in xiang_po or rpair in xiang_po:
                relations.append(xiang_po.get(pair, xiang_po.get(rpair)))

    # 检查三刑
    if '寅' in zhis_set and '巳' in zhis_set and '申' in zhis_set:
        relations.append('寅巳申刑')
    if '丑' in zhis_set and '戌' in zhis_set and '未' in zhis_set:
        relations.append('丑戌未刑')
    if '子' in zhis_set and '卯' in zhis_set:
        relations.append('子卯刑')
    zhi_count = {}
    for z in zhis:
        zhi_count[z] = zhi_count.get(z, 0) + 1
    for z in ['辰', '午', '酉', '亥']:
        if zhi_count.get(z, 0) >= 2:
            relations.append(f'{z}{z}自刑')

    return ' · '.join(relations) if relations else ''


def _get_wuxing_wangshuai(yue_zhi):
    """根据月令判断五行旺衰"""
    wangshuai_map = {
        '寅': {'旺': '木', '相': '火', '休': '水', '囚': '金', '死': '土'},
        '卯': {'旺': '木', '相': '火', '休': '水', '囚': '金', '死': '土'},
        '巳': {'旺': '火', '相': '土', '休': '木', '囚': '水', '死': '金'},
        '午': {'旺': '火', '相': '土', '休': '木', '囚': '水', '死': '金'},
        '申': {'旺': '金', '相': '水', '休': '土', '囚': '火', '死': '木'},
        '酉': {'旺': '金', '相': '水', '休': '土', '囚': '火', '死': '木'},
        '亥': {'旺': '水', '相': '木', '休': '金', '囚': '土', '死': '火'},
        '子': {'旺': '水', '相': '木', '休': '金', '囚': '土', '死': '火'},
        '辰': {'旺': '土', '相': '金', '休': '火', '囚': '木', '死': '水'},
        '戌': {'旺': '土', '相': '金', '休': '火', '囚': '木', '死': '水'},
        '丑': {'旺': '土', '相': '金', '休': '火', '囚': '木', '死': '水'},
        '未': {'旺': '土', '相': '金', '休': '火', '囚': '木', '死': '水'},
    }
    return wangshuai_map.get(yue_zhi, {'旺': '土', '相': '金', '休': '火', '囚': '木', '死': '水'})


def _apply_true_solar_time(year, month, day, hour, minute, location):
    """真太阳时计算"""
    result = {
        'adjusted': False,
        'original': f'{year}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:00',
        'true_solar_time': f'{year}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:00',
        'longitude': None,
        'offset_minutes': 0.0,
        'note': ''
    }

    if not location or not str(location).strip():
        result['note'] = '未提供地点，使用原时间'
        return result

    location_str = str(location).strip()

    city_longitude = {
        '北京': 116.4, '上海': 121.5, '广州': 113.3, '深圳': 114.1,
        '成都': 104.1, '杭州': 120.2, '南京': 118.8, '武汉': 114.3,
        '西安': 108.9, '重庆': 106.5, '天津': 117.2, '沈阳': 123.4,
        '长沙': 112.9, '郑州': 113.6, '济南': 117.0, '哈尔滨': 126.6,
        '福州': 119.3, '昆明': 102.7, '乌鲁木齐': 87.6, '拉萨': 91.1,
        '台北': 121.5, '香港': 114.2, '澳门': 113.5, '海口': 110.3,
        '合肥': 117.3, '南昌': 115.9, '贵阳': 106.7, '太原': 112.5,
        '石家庄': 114.5, '长春': 125.3, '兰州': 103.8, '银川': 106.3,
        '西宁': 101.8, '呼和浩特': 111.7, '南宁': 108.3
    }

    longitude = None

    if location_str in city_longitude:
        longitude = city_longitude[location_str]
        result['note'] = f'匹配城市：{location_str}'
    else:
        for city, lon in city_longitude.items():
            if city in location_str or location_str in city:
                longitude = lon
                result['note'] = f'模糊匹配城市：{city}'
                break

    if longitude is None:
        try:
            lon_val = float(location_str)
            if -180 <= lon_val <= 180:
                longitude = lon_val
                result['note'] = f'使用指定经度：{lon_val}'
        except ValueError:
            pass

    if longitude is None:
        result['note'] = f'无法识别地点"{location_str}"，使用原时间'
        return result

    offset = (longitude - 120.0) * 4.0
    result['longitude'] = longitude
    result['offset_minutes'] = round(offset, 2)

    from datetime import timedelta
    dt = datetime(year, month, day, hour, minute, 0)
    adjusted_dt = dt + timedelta(minutes=offset)

    result['adjusted'] = True
    result['true_solar_time'] = adjusted_dt.strftime('%Y-%m-%d %H:%M:%S')

    if abs(offset) < 1:
        result['note'] = f'经度修正小于1分钟，时间基本不变'
    else:
        direction = '加' if offset > 0 else '减'
        result['note'] = f'真太阳时：{direction}{abs(offset):.1f}分钟（经度{longitude}）'

    return result


# ================================================================
#  启动（多线程，防止请求阻塞）
# ================================================================
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8080))

    class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        """支持并发处理请求的多线程HTTP服务器"""
        allow_reuse_address = True
        daemon_threads = True

    server = ThreadedServer(('0.0.0.0', port), HuangliHandler)
    print(f'黄历App server running at http://0.0.0.0:{port}', flush=True)
    print(f'多线程模式已启用，并发请求不再互相阻塞', flush=True)
    server.serve_forever()