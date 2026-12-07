from aws_cdk import Aspects, CfnOutput, Stack, aws_iam
from constructs import Construct
from eoapi_cdk import StacBrowser

from permissions_boundary.infrastructure.construct import PermissionsBoundaryAspect
from s3_website.infrastructure.construct import VedaWebsite


class StacBrowserStack(Stack):
    """CDK stack for the stac-browser."""

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        stage: str,
        version_tag: str,
        stac_catalog_url: str,
        path_prefix: str | None = None,
        s3_prefix: str | None = None,
        permissions_boundary_policy_name: str | None = None,
        **kwargs,
    ) -> None:

        super().__init__(scope, id, **kwargs)

        # The BucketDeployment inside StacBrowser creates an IAM role, so this
        # stack needs the permissions boundary too (it is a separate stack from
        # VedaStack, which applies it to its own roles)
        if permissions_boundary_policy_name:
            permissions_boundary_policy = (
                aws_iam.ManagedPolicy.from_managed_policy_name(
                    self,
                    "permissions-boundary",
                    permissions_boundary_policy_name,
                )
            )
            aws_iam.PermissionsBoundary.of(self).apply(permissions_boundary_policy)
            Aspects.of(self).add(PermissionsBoundaryAspect(permissions_boundary_policy))

        website = VedaWebsite(self, "stac-browser-bucket", stage=stage)

        stac_browser_kwargs = {
            "github_repo_tag": version_tag,
            "stac_catalog_url": stac_catalog_url,
            "bucket_arn": website.bucket.bucket_arn,
        }
        if path_prefix:
            stac_browser_kwargs["path_prefix"] = path_prefix

        if s3_prefix:
            stac_browser_kwargs["s3_prefix"] = s3_prefix

        StacBrowser(self, "stac-browser", **stac_browser_kwargs)

        CfnOutput(self, "StacBrowserTag", value=version_tag)
