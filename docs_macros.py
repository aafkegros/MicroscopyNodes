from pathlib import Path


def on_files(files, config):
    """Offer the same Python files as downloads and inline examples."""
    from mkdocs.structure.files import File

    examples = Path(config.docs_dir).parent / "design/python_api/examples"
    for script in sorted(examples.rglob("*.py")):
        files.append(File.generated(
            config, f"examples/{script.relative_to(examples).as_posix()}",
            abs_src_path=str(script),
        ))


def define_env(env):
    @env.macro
    def youtube(video_id, width=360, height=200):
        return f'''
<div class="yt-lazy" data-id="{video_id}" style="width:{width}px; height:{height}px;">
  <div class="yt-thumbnail" style="background-image: url('https://img.youtube.com/vi/{video_id}/hqdefault.jpg');">
    <div class="yt-play-button"></div>
    <div class="yt-overlay-text">
      Click to load video from YouTube.<br />
      By clicking, you agree to YouTube’s privacy policy.
    </div>
  </div>
</div>
'''

    @env.macro
    def svg(name, css_style='icon'):
        # Adjust path relative to your mkdocs root directory
        full_path = Path(env.project_dir) / "docs" / "html_blender_icons" / f"{name}.svg"
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                return f'<span class="{css_style}">{f.read()}</span>'
        except Exception as e:
            return f"<!-- ERROR loading SVG: {e} -->"

