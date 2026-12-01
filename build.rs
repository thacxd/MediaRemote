fn main() {
    println!("cargo:rerun-if-changed=assets/MediaRemote.ico");
    println!("cargo:rerun-if-changed=assets/MediaRemote.rc");
    embed_resource::compile("assets/MediaRemote.rc", embed_resource::NONE)
        .manifest_required()
        .expect("compile the MediaRemote executable icon");
}
