from api_client.data.client import guihua_data_client


class GuihuaDataService:
    @classmethod
    def get_ky_college_list(cls, params):
        data = guihua_data_client.get_ky_college_list(params)
        return [{'name': d['name'], 'code': d['code']} for d in data]

    @classmethod
    def get_ky_college_major_list(cls, params):
        return guihua_data_client.get_ky_college_major_list(params)
