from rest_framework.generics import GenericAPIView

from django_ext.response import make_response


class BaseView(GenericAPIView):
    validator_class = None
    page = True

    def get_page(self):
        return self.page

    def get_validator_class(self):
        return self.validator_class

    def validate_request(self, data, return_dict=False):
        validator_class = self.get_validator_class()
        if validator_class is None:
            raise ValueError
        if return_dict:
            return validator_class.build_dict(data)
        return validator_class.build_dto(data)

    def finalize_response(self, request, response, *args, **kwargs):
        if response is None:
            response = make_response()
        return super().finalize_response(request, response, *args, **kwargs)
