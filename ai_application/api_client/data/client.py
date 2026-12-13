import json

from api_client.base_client import BaseClient


class GuihuaDataClient(BaseClient):
    host = 'http://yantucs-data-svc:8000'
    host_preview = 'https://yantucs-data.yantucs.com'
    # host_test = 'https://yantucs-data.kaoyan-vip.cn'
    host_local = 'http://127.0.0.1:8003'
    # host_local = 'http://yantucs-data.kaoyan-vip.cn'

    def get_ky_college_list(self, params):
        url = '/college/school_list/'
        params['is_brief'] = 1
        return self._get(url, params=params)

    def get_ky_department_list(self, params):
        url = '/college/school_department/'
        return self._get(url, params=params)

    def get_ky_major_list(self, params):
        url = '/college/major_list/'
        return self._get(url, params=params)
    
    def get_ky_college_major_list(self, params):
        url = '/college/school_major_list/'
        return self._get(url, params=params)
    
    def get_ky_college_major_name(self, params):
        url = '/college/school_major_name/'
        return self._get(url, params=params)

    def get_ky_major_department_list(self, params):
        url = '/college/major_departments/'
        return self._get(url, params=params)
    
    def get_ky_college_major_department_codes(self, params):
        print(json.dumps(params, ensure_ascii=False))
        url = '/college/school_major_department_codes/'
        return self._post(url, data=params)
    
    # 获取多个院校专业的考试科目信息和报考信息
    def get_ky_data_info(self, params):
        url = '/college/kaoyan_learn_info/'
        return self._post(url, data=params)
    
    # 获取单个院校专业的考试科目信息和报考信息
    def get_ky_data_info_one(self, params):
        url = '/college/kaoyan_learn_info_one/'
        return self._post(url, data=params)
    
    # 获取复试/拟录取名单
    def get_ky_name_list(self, params):
        url = '/college/kaoyan_name_list/'
        return self._post(url, data=params)

    def get_ky_adjustment_info(self, params):
        url = '/college/school_adjust_info/'
        return self._get(url, params=params)

    # 获取考研门类信息
    def get_ky_major_query(self, params):
        url = '/college/major_query/'
        return self._get(url, params=params)

guihua_data_client = GuihuaDataClient()
