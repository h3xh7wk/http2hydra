import os
import shlex
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from http2hydra.command_builder import build_hydra_command
from http2hydra.models import HttpRequest, Parameter, ParameterSet


class HydraCommandBuilderTests(unittest.TestCase):
    def make_request(self, method="POST", path="/login", port=None, headers=None, body=""):
        headers = headers or []
        return HttpRequest(
            method=method,
            path=path,
            version="HTTP/1.1",
            headers=[("Host", "example.com")] + headers,
            body=body,
            host="example.com",
            port=port,
        )

    def make_parameters(self, items, style="form", source=""):
        parameters = [Parameter(name, value, value) for name, value in items]
        return ParameterSet(parameters=parameters, style=style, source=source or "&".join(f"{k}={v}" for k, v in items))

    def test_post_command_with_headers(self):
        request = self.make_request(
            headers=[
                ("Cookie", "session:abc"),
                ("X-Test", "value with : colon"),
            ],
            body="user=demo&pass=letmein",
        )
        parameters = self.make_parameters([("user", "demo"), ("pass", "letmein")])
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="both",
            username_value=None,
            username_list="users.txt",
            password_value=None,
            password_list="passes.txt",
            failure_message="invalid",
        )

        self.assertIn("http-post-form", command)
        self.assertIn("H=Cookie\\: session\\:abc", command)
        self.assertIn("H=X-Test\\: value with \\: colon", command)
        form_spec = shlex.split(command)[-1]
        self.assertIn("F=invalid", form_spec)

    def test_https_uses_default_port(self):
        request = self.make_request(method="GET", path="/", port=443)
        parameters = self.make_parameters([("user", "demo"), ("pass", "secret")], style="query")
        command = build_hydra_command(
            request=request,
            https=True,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="password",
            username_value="demo",
            username_list=None,
            password_value=None,
            password_list="passes.txt",
            failure_message="fail",
        )

        self.assertIn("https-get-form", command)
        self.assertNotIn(" -s ", command)
        self.assertNotIn("?user=demo", command.split()[-1])

    def test_non_default_port(self):
        request = self.make_request(port=8080)
        parameters = self.make_parameters([("user", "demo"), ("pass", "secret")])
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="username",
            username_value=None,
            username_list="users.txt",
            password_value="Password123!",
            password_list=None,
            failure_message="fail",
        )

        self.assertIn(" -s 8080 ", command)
        self.assertIn("^USER^", command)
        self.assertIn("^PASS^", command)

    def test_json_payload_serialization(self):
        request = self.make_request(body='{"credentials":{"user":"demo","pass":"letmein"}}')
        parameters = ParameterSet(
            parameters=[
                Parameter("credentials.user", "demo", "demo", ("credentials", "user")),
                Parameter("credentials.pass", "letmein", "letmein", ("credentials", "pass")),
            ],
            style="json",
            source='{"credentials":{"user":"demo","pass":"letmein"}}',
        )
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="both",
            username_value=None,
            username_list="users.txt",
            password_value=None,
            password_list="passes.txt",
            failure_message="invalid",
        )
        form_spec = shlex.split(command)[-1]
        normalized = form_spec.replace("\\", "")
        self.assertIn('{"credentials":{"user":"^USER^","pass":"^PASS^"}}', normalized)

    def test_manual_template_passthrough(self):
        request = self.make_request(body="ignored")
        parameters = ParameterSet(parameters=[], style="raw", source="")
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="password",
            username_value="demo",
            username_list=None,
            password_value=None,
            password_list="passes.txt",
            failure_message="fail",
            custom_parameter_string='{"email":"^USER^","password":"^PASS^"}',
        )
        form_spec = shlex.split(command)[-1]
        normalized = form_spec.replace("\\", "")
        self.assertIn('{"email":"^USER^","password":"^PASS^"}', normalized)
        self.assertIn('F=fail', normalized)

    def test_failure_prefix_passthrough(self):
        request = self.make_request()
        parameters = self.make_parameters([("user", "demo"), ("pass", "secret")])
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="both",
            username_value=None,
            username_list="users.txt",
            password_value=None,
            password_list="passes.txt",
            failure_message="F=login_failed",
        )
        form_spec = shlex.split(command)[-1]
        self.assertIn('F=login_failed', form_spec)

    def test_failure_message_with_spaces_is_escaped(self):
        request = self.make_request()
        parameters = self.make_parameters([("user", "demo"), ("pass", "secret")])
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="both",
            username_value=None,
            username_list="users.txt",
            password_value=None,
            password_list="passes.txt",
            failure_message="Login Failed",
        )
        form_spec = shlex.split(command)[-1]
        self.assertIn("F=Login\\ Failed", form_spec)

    def test_failure_component_is_last(self):
        request = self.make_request()
        parameters = self.make_parameters([("user", "demo"), ("pass", "secret")])
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="both",
            username_value=None,
            username_list="users.txt",
            password_value=None,
            password_list="passes.txt",
            failure_message="invalid",
        )
        form_spec = shlex.split(command)[-1].strip('"')
        self.assertTrue(form_spec.endswith("F=invalid"))

    def test_extra_options_are_inserted_before_target(self):
        request = self.make_request()
        parameters = self.make_parameters([("user", "demo"), ("pass", "secret")])
        command = build_hydra_command(
            request=request,
            https=False,
            parameters=parameters,
            username_index=0,
            password_index=1,
            mode="both",
            username_value=None,
            username_list="users.txt",
            password_value=None,
            password_list="passes.txt",
            failure_message="invalid",
            extra_options=["-t", "32", "-V", "-q"],
        )
        parts = shlex.split(command)
        self.assertIn("-t", parts)
        self.assertIn("-V", parts)
        self.assertIn("-q", parts)
        self.assertLess(parts.index("-t"), parts.index("example.com"))

if __name__ == "__main__":
    unittest.main()
