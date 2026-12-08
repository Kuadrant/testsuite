"""This module implements an KubernetesCLI interface using oc/kubectl binary commands."""

import logging
from functools import cached_property
from typing import Optional
from urllib.parse import urlparse
import tempfile
import yaml

import openshift_client as oc
from openshift_client import Context, OpenShiftPythonException

from testsuite.kubernetes.openshift.api_server import APIServerCR
from testsuite.kubernetes.openshift.route import OpenshiftRoute
from testsuite.kubernetes.service import Service
from .service_account import ServiceAccount
from .deployment import Deployment
from .secret import Secret

logger = logging.getLogger(__name__)


class KubernetesClient:
    """KubernetesClient is a helper class for invoking kubectl commands"""

    # pylint: disable=too-many-public-methods

    def __init__(self, project: str = None, api_url: str = None, token: str = None, kubeconfig_path: str = None):
        self._project = project
        self._api_url = api_url
        self._token = token
        self._kubeconfig_path = kubeconfig_path

    @classmethod
    def from_context(cls, context: Context) -> "KubernetesClient":
        """Creates self from the context"""
        return cls(context.get_project(), context.get_api_url(), context.get_token(), context.get_kubeconfig_path())

    def change_project(self, project) -> "KubernetesClient":
        """Return new self with a different project"""
        return KubernetesClient(project, self._api_url, self._token, self._kubeconfig_path)

    @cached_property
    def context(self):
        """Prepare context for command execution"""
        context = Context()

        context.project_name = self._project
        context.api_server = self._api_url
        context.token = self._token
        context.kubeconfig_path = self._kubeconfig_path

        return context

    @property
    def current_context_name(self) -> str:
        """Returns the current context name from the kubeconfig"""
        if self._kubeconfig_path is None:
            raise ValueError("Kubeconfig path is not set")
        return self.do_action("config", "current-context").out().strip()

    @property
    def kubeconfig_path(self):
        """Returns kubeconfig path"""
        return self._kubeconfig_path

    @property
    def api_url(self):
        """Returns real API url"""
        return self._api_url or self.inspect_context(jsonpath="{.clusters[*].cluster.server}")

    @property
    def token(self):
        """Returns real Kubernetes token"""
        return self._token or self.inspect_context(jsonpath="{.users[*].user.token}", raw=True)

    def get_service_account(self, name: str):
        """Select service account by the name and return testsuite ServiceAccount object wrapping it"""
        with self.context:
            return oc.selector(f"sa/{name}").object(cls=ServiceAccount)

    @cached_property
    def apps_url(self):
        """Return URL under which all routes are routed"""
        hostname = urlparse(self.api_url).hostname
        return "apps." + hostname.split(".", 1)[1]

    @cached_property
    def console_url(self):
        """Return URL of the OpenShift console"""
        return f"https://console-openshift-console.{self.apps_url}"

    @property
    def project(self):
        """Returns real Kubernetes namespace name"""
        with self.context:
            return oc.get_project_name()

    @property
    def project_ns(self):
        """Returns the configured namespace name, without querying the cluster"""
        return self._project

    @property
    def connected(self):
        """Returns True, if user is logged in and the project exists"""
        try:
            self.do_action("get", "ns", self._project)
        except OpenShiftPythonException:
            return False
        return True

    @property
    def is_reachable(self):
        """Returns True if the cluster is reachable, without depending on any specific namespace."""
        try:
            self.do_action("api-versions")
        except OpenShiftPythonException as e:
            logger.warning("Cluster is not reachable: %s", e)
            return False
        return True

    @cached_property
    def ocp_version(self) -> Optional[str]:
        """Returns the OpenShift version (major.minor) or None if not available."""
        result = self.do_action(
            "get", "clusterversion", "version", "-o", "jsonpath={.status.history[0].version}", auto_raise=False
        )
        if result.status() != 0:
            return None
        version_str = result.out().strip()
        parts = version_str.split(".")
        if len(parts) >= 2:
            return f"{parts[0]}.{parts[1]}"
        return None

    def get_secret(self, name):
        """Returns dict-like structure for accessing secret data"""
        with self.context:
            return oc.selector(f"secret/{name}").object(cls=Secret)

    def service_exists(self, name) -> bool:
        """Returns True if service with the given name exists"""
        with self.context:
            return oc.selector(f"svc/{name}").count_existing() == 1

    def get_route(self, name):
        """Returns dict-like structure for accessing secret data"""
        with self.context:
            return oc.selector(f"route/{name}").object(cls=OpenshiftRoute)

    def get_routes_for_service(self, service_name: str) -> list[OpenshiftRoute]:
        """Returns list of routes for given service"""
        with self.context:
            return oc.selector("route", field_selectors={"spec.to.name": service_name}).objects(cls=OpenshiftRoute)

    def get_service(self, service_name: str):
        """Returns dict-like structure for accessing service data"""
        with self.context:
            return oc.selector(f"service/{service_name}").object(cls=Service)

    def get_deployment(self, name: str):
        """Returns dict-like structure for accessing deployment data"""
        with self.context:
            return oc.selector(f"deployment/{name}").object(cls=Deployment)

    @property
    def api_server_cr(self):
        """Returns the cluster-scoped APIServer CR singleton"""
        with self.context:
            return oc.selector("apiserver.config.openshift.io/cluster").object(cls=APIServerCR)

    def do_action(self, verb: str, *args, stdin_str=None, auto_raise: bool = True, parse_output: bool = False):
        """Run an oc command."""
        with self.context:
            result = oc.invoke(verb, args, stdin_str=stdin_str, auto_raise=auto_raise)
            if parse_output:
                return oc.APIObject(string_to_model=result.out())
            return result

    def inspect_context(self, jsonpath=None, raw=False):
        """Returns jsonpath from the current context"""
        action = ["config", "view", "--minify=true", f"--raw={raw}"]
        if jsonpath:
            action.append(f'--output=jsonpath="{jsonpath}"')
        return self.do_action(*action).out().replace('"', "").strip()

    @property
    def project_exists(self):
        """Returns True if the project exists"""
        try:
            self.do_action("get", f"project/{self.project}")
            return True
        except oc.OpenShiftPythonException:
            return False

    def apply_from_string(self, string, cls, cmd_args=None):
        """Applies new object from the string to the server and returns it wrapped in the class"""
        with self.context:
            selector = oc.apply(string, cmd_args=cmd_args)
            obj = selector.object(cls=cls)
            obj.context = self.context
        return obj

    def create_merged_kubeconfig(self, cluster2: "KubernetesClient") -> str:
        """
        Creates a merged kubeconfig from this instance and another KubernetesClient instance.
        Returns the path to the temporary kubeconfig file.
        """
        with self.context:
            config1_yaml = oc.invoke("config", ["view", "--minify=true", "--flatten=true"]).out()
        with cluster2.context:
            config2_yaml = oc.invoke("config", ["view", "--minify=true", "--flatten=true"]).out()

        config1 = yaml.safe_load(config1_yaml)
        config2 = yaml.safe_load(config2_yaml)

        merged_config = config1.copy()
        merged_config["clusters"].extend(config2.get("clusters", []))
        merged_config["contexts"].extend(config2.get("contexts", []))
        merged_config["users"].extend(config2.get("users", []))

        with tempfile.NamedTemporaryFile(mode="w", suffix=".kubeconfig", delete=False) as temp_file:
            yaml.safe_dump(merged_config, temp_file)
            return temp_file.name
